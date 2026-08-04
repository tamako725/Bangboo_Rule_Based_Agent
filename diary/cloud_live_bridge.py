"""邦布公网浏览器联调桥：复用原 B/C/D/decision 逻辑，不修改原代码。"""

import asyncio
import json
import os

# These limits must be set before importing OpenCV/numpy and before the visual
# stack creates its native thread pools. Without them, MediaPipe, ONNX Runtime
# and BLAS can each create a pool sized to the whole cloud host.
CPU_THREADS = max(1, int(os.environ.get("BOMBU_CPU_THREADS", "2")))
for _thread_env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ[_thread_env] = str(CPU_THREADS)
os.environ["TF_NUM_INTRAOP_THREADS"] = str(CPU_THREADS)
os.environ["TF_NUM_INTEROP_THREADS"] = "1"

import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from aiohttp import WSMsgType, web
import vad_ws_proxy

cv2.setNumThreads(CPU_THREADS)


ROOT = Path(__file__).resolve().parent.parent
# 云平台的端口代理从容器外接入，默认必须监听所有网卡；仍可通过环境变量
# 改回 127.0.0.1，供只需要本机访问的场景使用。
HOST = os.environ.get("BOMBU_WEB_HOST", "0.0.0.0")
PORT = int(os.environ.get("BOMBU_WEB_PORT", "6008"))
AUDIO_UDP_PORT = int(os.environ.get("BOMBU_BROWSER_AUDIO_PORT", "6009"))
DLINE_UDP_PORT = int(os.environ.get("BOMBU_BROWSER_DLINE_PORT", "6010"))
TEXT_UDP_PORT = int(os.environ.get("BOMBU_BROWSER_TEXT_PORT", "6011"))
TEXT_STATE_FILE_PATH = str(ROOT / "bombu_text_state.json")


class BridgeState:
    def __init__(self):
        self.condition = threading.Condition()
        self.input_frame = None
        self.output_jpeg = None
        self.frame_seq = 0
        self.output_seq = 0
        self.browser_connected = False
        self.audio_packets = 0
        self.serial_lines = 0
        self.text_messages = 0
        self.started_at = time.time()
        self.pipeline_status = "等待浏览器摄像头"
        self.pipeline_error = ""
        self.diary_status = "尚未生成"
        self.diary_error = ""
        self.diary_thread = None
        self.asr_service_status = "checking"
        self.asr_service_error = ""
        self.asr_service_checked_at = 0.0

    def set_input(self, frame):
        with self.condition:
            self.input_frame = frame
            self.frame_seq += 1
            self.browser_connected = True
            self.condition.notify_all()

    def get_input(self, last_seq, timeout=5.0):
        with self.condition:
            self.condition.wait_for(lambda: self.frame_seq > last_seq, timeout=timeout)
            # A timeout means there is no new browser frame. Do not return the
            # cached final frame: doing so runs the complete visual pipeline
            # again after every timeout, even after the browser disconnects.
            if self.input_frame is None or self.frame_seq <= last_seq:
                return False, None, last_seq
            return True, self.input_frame.copy(), self.frame_seq

    def set_output(self, frame):
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if ok:
            with self.condition:
                self.output_jpeg = encoded.tobytes()
                self.output_seq += 1
                self.condition.notify_all()


STATE = BridgeState()


def _monitor_asr_service():
    """Observe 6006 without ever owning or rewriting its state file."""
    health_url = os.environ.get("BOMBU_ASR_HEALTH_URL", "http://127.0.0.1:6006/health")
    while True:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("ready"):
                STATE.asr_service_status = "ready"
                STATE.asr_service_error = ""
            else:
                STATE.asr_service_status = "loading"
                STATE.asr_service_error = str(payload.get("error") or "")
        except Exception as exc:
            STATE.asr_service_status = "disconnected"
            STATE.asr_service_error = f"{type(exc).__name__}: {exc}"
        STATE.asr_service_checked_at = time.time()
        time.sleep(2.0)


class BrowserVideoCapture:
    def __init__(self, *_args, **_kwargs):
        self.opened = True
        self.last_seq = 0

    def isOpened(self):
        return self.opened

    def read(self):
        ok, frame, seq = STATE.get_input(self.last_seq)
        if ok:
            self.last_seq = seq
        return ok, frame

    def release(self):
        self.opened = False

    def set(self, *_args):
        return True

    def get(self, prop):
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return 1280
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return 720
        return 0


def _patch_cv2():
    cv2.VideoCapture = BrowserVideoCapture
    cv2.namedWindow = lambda *_a, **_k: None
    cv2.imshow = lambda _name, frame: STATE.set_output(frame)
    cv2.waitKey = lambda *_a, **_k: -1
    cv2.getWindowProperty = lambda *_a, **_k: 1.0
    cv2.destroyAllWindows = lambda: None


def _run_pipeline():
    profile_process=None
    text_process=None
    try:
        os.chdir(ROOT)
        sys.path.insert(0, str(ROOT))
        # 云机镜像可能预置一个空的 OMP_NUM_THREADS；setdefault 不会覆盖空值，
        # libgomp 随后会反复打印 "Invalid value"。联调进程固定单线程，既避开
        # 这个环境差异，也不改动原本面向 Mac 的 B/C/D 线代码。
        os.environ["OMP_NUM_THREADS"] = "1"
        os.environ["BOMBU_BROWSER_AUDIO_PORT"] = str(AUDIO_UDP_PORT)
        os.environ["BOMBU_BROWSER_DLINE_PORT"] = str(DLINE_UDP_PORT)
        os.environ["BOMBU_PROFILE_WORKER_EXTERNAL"] = "1"
        os.environ["BOMBU_BROWSER_TEXT_PORT"] = str(TEXT_UDP_PORT)
        os.environ["BOMBU_TEXT_STATE_PATH"] = TEXT_STATE_FILE_PATH
        _patch_cv2()
        profile_worker=ROOT/"diary"/"profile_process_worker.py"
        profile_process=subprocess.Popen([sys.executable,str(profile_worker)],env=dict(os.environ))
        text_worker=ROOT/"diary"/"cloud_text_worker.py"
        text_process=subprocess.Popen([sys.executable,str(text_worker)],env=dict(os.environ))
        STATE.pipeline_status = "加载视觉模型"
        import bombu_live_demo as demo

        original_audio_reader = demo.AudioStateReader
        class CloudCombinedAudioStateReader:
            def __init__(self, path):
                self.audio = original_audio_reader(path)
                self.text = original_audio_reader(TEXT_STATE_FILE_PATH)
            def read(self):
                audio_state, audio_events = self.audio.read()
                text_state, text_events = self.text.read()
                try:
                    payload = json.loads(Path(TEXT_STATE_FILE_PATH).read_text(encoding="utf-8"))
                    fresh = bool(text_state.get("asr_text")) and time.time() - float(payload.get("written_at") or 0.0) <= 5.0
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    fresh = False
                if fresh:
                    audio_state = text_state
                events = {key: bool(audio_events.get(key) or text_events.get(key)) for key in demo.EVENT_COUNTER_KEYS}
                return audio_state, events
        demo.AudioStateReader = CloudCombinedAudioStateReader


        def start_browser_audio_subprocess():
            env = dict(os.environ)
            env["BOMBU_AUDIO_STATE_PATH"] = demo.AUDIO_STATE_FILE_PATH
            # 6006 owns browser VAD/ASR; avoid loading a duplicate model stack.
            worker = ROOT / "diary" / "guided_audio_state_worker.py"
            return subprocess.Popen([sys.executable, str(worker)], env=env)

        def start_browser_dline_subprocess():
            env = dict(os.environ)
            env["BOMBU_DLINE_STATE_PATH"] = demo.DLINE_STATE_FILE_PATH
            worker = ROOT / "diary" / "browser_dline_worker.py"
            return subprocess.Popen([sys.executable, str(worker)], env=env)

        demo.start_audio_subprocess = start_browser_audio_subprocess
        demo.start_dline_subprocess = start_browser_dline_subprocess
        STATE.pipeline_status = "联调运行中"
        demo.main()
        STATE.pipeline_status = "联调已停止"
    except BaseException as exc:
        STATE.pipeline_status = "联调异常"
        STATE.pipeline_error = f"{type(exc).__name__}: {exc}"
        print("[CloudBridge] pipeline failed:", STATE.pipeline_error, flush=True)
    finally:
        if profile_process is not None and profile_process.poll() is None:
            profile_process.terminate()
            try:profile_process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:profile_process.kill()
        if text_process is not None and text_process.poll() is None:
            text_process.terminate()
            try:text_process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:text_process.kill()


HTML = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>邦布公网联调</title><style>
body{margin:0;background:#0d1117;color:#e6edf3;font:15px system-ui,sans-serif}.wrap{max-width:1280px;margin:auto;padding:20px}
h1{margin:0 0 8px}.hint{color:#9da7b3}.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:16px 0}
button{padding:10px 16px;border:0;border-radius:8px;background:#238636;color:white;font-weight:700;cursor:pointer}button.stop{background:#da3633}
input[type=text]{flex:1;min-width:240px;padding:10px 12px;border:1px solid #484f58;border-radius:8px;background:#0d1117;color:#e6edf3;font-size:16px}
.pill{padding:7px 10px;border-radius:999px;background:#21262d}.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.card{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:12px}.card h3{margin:0 0 10px}
.guide{font-size:18px;line-height:1.5;margin:8px 0}.vad-meters{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:14px 0}.vad-meter{height:12px;background:#07101b;border-radius:99px;overflow:hidden;margin-top:6px}.vad-meter i{display:block;height:100%;width:0;background:linear-gradient(90deg,#56a8ff,#45d483)}.result-text{font-size:20px;min-height:34px;color:#bcd0e4}
video,img{width:100%;aspect-ratio:16/9;background:#000;object-fit:contain;border-radius:8px}
.diary-card{margin-top:14px}.diary-text{white-space:pre-wrap;line-height:1.8;font:16px system-ui,sans-serif;color:#f2eadf;background:#0d1117;padding:18px;border-radius:8px;min-height:80px}
.subtitle{margin:12px 0;padding:12px 16px;border-radius:10px;background:#1f2937;color:#f8fafc;font-size:18px;min-height:26px}.subtitle.listening{border-left:4px solid #3fb950;color:#9be9a8}
@media(max-width:800px){.grid{grid-template-columns:1fr}}
</style></head><body><div class="wrap"><h1>邦布公网联调</h1>
<div class="hint">点击开始后授权摄像头和麦克风。原始画面上传云机，处理结果从右侧返回。</div>
<div class="bar"><button id="start">开始摄像头/麦克风</button><button id="serial">连接 ESP 串口</button><button id="diary">生成今日日记</button><button id="stop" class="stop">停止</button>
<span class="pill" id="conn">未连接</span><span class="pill" id="serialStatus">ESP 未连接</span><span class="pill" id="status">等待后端</span></div>
<div id="subtitle" class="subtitle">字幕：等待说话…</div>
<div class="card"><h3>VAD / ASR 实时引导</h3><div id="vadGuide" class="guide">点击上方“开始摄像头/麦克风”，先安静 2.5 秒。</div><div class="vad-meters"><div>RMS <b id="vadRms">0</b> / 门槛 <b id="vadRmsTh">-</b><div class="vad-meter"><i id="vadRmsFill"></i></div></div><div>VAD <b id="vadProb">0</b> / 门槛 <b id="vadProbTh">-</b><div class="vad-meter"><i id="vadProbFill"></i></div></div></div><div id="vadResult" class="result-text">等待识别结果……</div><div class="bar"><button id="vadApprove" disabled>认可并记录参数</button><button id="vadRetry" class="stop" disabled>不认可，继续调节</button></div></div>
<div class="bar"><input id="textMessage" type="text" maxlength="1000" autocomplete="off" placeholder="静音办公：在这里输入想对邦布说的话"><button id="sendText">发送文字</button><span class="pill" id="textStatus">文字输入就绪</span></div>
<div class="grid"><div class="card"><h3>浏览器原始输入</h3><video id="local" autoplay muted playsinline></video></div>
<div class="card"><h3>邦布处理结果</h3><img id="result" src="/frame.jpg" alt="等待云端处理首帧"></div></div>
<div class="card diary-card"><h3>伊埃斯的日记</h3><div id="diaryText" class="diary-text">还没有可读的日记。</div></div></div>
<canvas id="canvas" hidden></canvas><script>
let ws,vadWs,vadSend=false,stream,timer,audioCtx,source,processor,serialPort,serialReader,lastOutputSeq=-1,statusBusy=false,videoEncoding=false; const $=id=>document.getElementById(id);
function downsample(input,srcRate,dstRate){let n=Math.floor(input.length*dstRate/srcRate),out=new Float32Array(n),r=srcRate/dstRate;for(let i=0;i<n;i++){let a=Math.floor(i*r),b=Math.min(input.length,Math.floor((i+1)*r)),s=0;for(let j=a;j<b;j++)s+=input[j];out[i]=s/Math.max(1,b-a)}return out}
function vadThresholds(m){if(m.vad_threshold!=null)$("vadProbTh").textContent=m.vad_threshold;if(m.rms_threshold!=null)$("vadRmsTh").textContent=m.rms_threshold}function handleVadMessage(e){let m=JSON.parse(e.data);vadThresholds(m);if(m.type==="ready"){vadSend=true;$("vadGuide").textContent=m.text}else if(m.type==="meter"){$("vadRms").textContent=m.rms.toFixed(5);$("vadProb").textContent=m.vad.toFixed(3);$("vadRmsFill").style.width=Math.min(100,m.rms/.04*100)+"%";$("vadProbFill").style.width=m.vad*100+"%"}else if(m.type==="guide"){$("vadGuide").textContent=m.text;$("subtitle").classList.toggle("listening",m.level==="listening");if(m.level==="listening")$("subtitle").textContent="正在聆听…";vadSend=m.level!=="recognizing"}else if(m.type==="result"){vadSend=false;$("vadResult").textContent=m.text||"（没有识别出文字）";$("subtitle").textContent=m.text?"字幕："+m.text:"字幕：未识别出文字";$("vadApprove").disabled=$("vadRetry").disabled=false}else if(m.type==="approved"){$("vadApprove").disabled=$("vadRetry").disabled=true;$("vadResult").textContent="参数已记录，可以继续说话";vadSend=true}}
async function start(){try{
 const current=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');ws=current;current.binaryType='arraybuffer';
vadWs=new WebSocket('wss://u1073577-lg7u-689fb2cb.weste.seetacloud.com:8443/ws');vadWs.binaryType='arraybuffer';vadWs.onmessage=handleVadMessage;vadWs.onclose=()=>{$("vadGuide").textContent="VAD连接已断开，请点击停止后重新开始";vadSend=false};vadWs.onerror=()=>{$("vadGuide").textContent="VAD连接失败"};
 current.onopen=()=>{if(ws===current)$('conn').textContent='WebSocket 已连接'};current.onclose=()=>{if(ws===current)$('conn').textContent='WebSocket 已断开'};
 stream=await navigator.mediaDevices.getUserMedia({video:{width:{ideal:640},height:{ideal:360}},audio:{channelCount:1,echoCancellation:false,noiseSuppression:false,autoGainControl:false}});$('local').srcObject=stream;
 const c=$('canvas'),ctx=c.getContext('2d');c.width=640;c.height=360;timer=setInterval(()=>{if(!ws||ws.readyState!==1||!$('local').videoWidth||videoEncoding||ws.bufferedAmount>256000)return;videoEncoding=true;ctx.drawImage($('local'),0,0,640,360);c.toBlob(async b=>{try{if(b&&ws&&ws.readyState===1&&ws.bufferedAmount<=256000){let x=new Uint8Array(1+b.size);x[0]=86;x.set(new Uint8Array(await b.arrayBuffer()),1);ws.send(x)}}finally{videoEncoding=false}},'image/jpeg',.65)},1000);
 audioCtx=new AudioContext();source=audioCtx.createMediaStreamSource(stream);processor=audioCtx.createScriptProcessor(2048,1,1);let silentGain=audioCtx.createGain();silentGain.gain.value=0;processor.onaudioprocess=e=>{if(vadSend&&vadWs&&vadWs.readyState===1){let f=downsample(e.inputBuffer.getChannelData(0),audioCtx.sampleRate,16000);vadWs.send(f.buffer)}};source.connect(processor);processor.connect(silentGain);silentGain.connect(audioCtx.destination);
 }catch(e){alert('无法启动设备：'+e.message)}}
async function connectSerial(){if(!('serial' in navigator)){alert('当前浏览器不支持 Web Serial，请使用桌面版 Chrome/Edge 并通过 HTTPS 访问');return}if(!ws||ws.readyState!==1){alert('请先启动摄像头/麦克风，等待 WebSocket 连接');return}try{serialPort=await navigator.serial.requestPort();await serialPort.open({baudRate:115200});$('serialStatus').textContent='ESP 已连接';serialReader=serialPort.readable.getReader();const decoder=new TextDecoder();let pending='';while(true){const {value,done}=await serialReader.read();if(done)break;pending+=decoder.decode(value,{stream:true});const lines=pending.split(/\r?\n/);pending=lines.pop();for(const line of lines){if(line&&ws&&ws.readyState===1){const b=new TextEncoder().encode(line);const x=new Uint8Array(1+b.length);x[0]=68;x.set(b,1);ws.send(x)}}}}catch(e){$('serialStatus').textContent='ESP 连接失败';alert('串口连接失败：'+e.message)}finally{if(serialReader){serialReader.releaseLock();serialReader=null}}}
async function loadDiary(){try{let r=await fetch('/diary/latest',{cache:'no-store'});if(r.status===404){$('diaryText').textContent='还没有可读的日记。';return}let j=await r.json();$('diaryText').textContent=j.content}catch(e){$('diaryText').textContent='读取日记失败：'+e.message}}
async function generateDiary(){try{let r=await fetch('/diary/generate',{method:'POST'}),j=await r.json();if(!r.ok)throw new Error(j.error||'提交失败');$('status').textContent=j.status}catch(e){alert('日记生成失败：'+e.message)}}
async function sendText(){let input=$("textMessage"),message=input.value.trim();if(!message)return;$("sendText").disabled=true;$("textStatus").textContent="发送中…";try{let r=await fetch("/dialog/text",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:message})}),j=await r.json();if(!r.ok)throw new Error(j.error||"提交失败");input.value="";$("textStatus").textContent="已发送："+j.text}catch(e){$("textStatus").textContent="发送失败";alert("文字发送失败："+e.message)}finally{$("sendText").disabled=false;input.focus()}}
async function stop(){clearInterval(timer);if(stream)stream.getTracks().forEach(t=>t.stop());if(processor)processor.disconnect();if(source)source.disconnect();if(audioCtx)audioCtx.close();if(serialReader)await serialReader.cancel();if(serialPort)await serialPort.close();serialPort=null;$('serialStatus').textContent='ESP 未连接';if(ws)ws.close();if(vadWs)vadWs.close();vadSend=false}
let lastDiaryStatus='';$('start').onclick=start;$('serial').onclick=connectSerial;$('diary').onclick=generateDiary;$('sendText').onclick=sendText;$('textMessage').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)sendText()};$('stop').onclick=stop;$('vadApprove').onclick=()=>{if(vadWs)vadWs.send(JSON.stringify({type:'approve'}));$('vadApprove').disabled=$('vadRetry').disabled=true};$('vadRetry').onclick=()=>{if(vadWs)vadWs.send(JSON.stringify({type:'retry'}));$('vadApprove').disabled=$('vadRetry').disabled=true;vadSend=true};loadDiary();setInterval(async()=>{if(statusBusy)return;statusBusy=true;try{let s=await(await fetch('/status',{cache:'no-store'})).json();$('status').textContent=s.pipeline_status+' · 输入 '+s.input_frames+' / 输出 '+s.output_frames+' / 音频 '+s.audio_packets+' · 文字 '+s.text_messages+' / 串口 '+s.serial_lines+(s.pipeline_error?' · '+s.pipeline_error:'')+' · 日记 '+s.diary_status+(s.diary_error?'('+s.diary_error+')':'');if(!vadWs||vadWs.readyState!==1){let sub=$('subtitle');sub.classList.toggle('listening',!!s.speech_detected);sub.textContent=s.asr_text?'字幕：'+s.asr_text:(s.speech_detected?'正在聆听…':'字幕：等待说话…');}if(s.diary_status==='生成成功'&&lastDiaryStatus!==s.diary_status)loadDiary();lastDiaryStatus=s.diary_status;if(s.output_frames>0&&s.output_frames!==lastOutputSeq){lastOutputSeq=s.output_frames;$('result').src='/frame.jpg?seq='+s.output_frames}}catch(e){}finally{statusBusy=false}},500);
</script></body></html>'''


async def index(_request):
    return web.Response(text=HTML, content_type="text/html", headers={"Cache-Control": "no-store"})


async def websocket_handler(request):
    ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024, heartbeat=20)
    await ws.prepare(request)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    STATE.browser_connected = True
    try:
        async for msg in ws:
            if msg.type != WSMsgType.BINARY or not msg.data:
                continue
            kind, payload = msg.data[0], msg.data[1:]
            if kind == 86:  # V: JPEG video
                frame = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
                if frame is not None:
                    STATE.set_input(frame)
            elif kind == 65:  # A: float32 mono 16kHz
                udp.sendto(payload, ("127.0.0.1", AUDIO_UDP_PORT))
                STATE.audio_packets += 1
            elif kind == 68:  # D: ESP32 serial line (UTF-8)
                udp.sendto(payload, ("127.0.0.1", DLINE_UDP_PORT))
                STATE.serial_lines += 1
    finally:
        STATE.browser_connected = False
        udp.close()
    return ws


async def mjpeg_stream(_request):
    response = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame", "Cache-Control": "no-store"})
    await response.prepare(_request)
    last_seq = -1
    try:
        while True:
            with STATE.condition:
                jpeg, seq = STATE.output_jpeg, STATE.output_seq
            if jpeg and seq != last_seq:
                await response.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                last_seq = seq
            await asyncio.sleep(0.05)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return response


async def latest_frame(_request):
    """返回普通 JPEG 短响应，避免公网反向代理缓冲 MJPEG 长连接。"""
    with STATE.condition:
        jpeg, seq = STATE.output_jpeg, STATE.output_seq
    if not jpeg:
        return web.Response(status=204, headers={"Cache-Control": "no-store"})
    return web.Response(body=jpeg, content_type="image/jpeg", headers={
        "Cache-Control": "no-store", "X-Frame-Seq": str(seq)})


async def text_dialog_handler(request):
    try:
        payload = await request.json()
    except (json.JSONDecodeError, TypeError):
        return web.json_response({"error": "请求必须是 JSON"}, status=400)
    text = str(payload.get("text") or "").strip()
    if not text:
        return web.json_response({"error": "文字内容不能为空"}, status=400)
    if len(text) > 1000:
        return web.json_response({"error": "文字内容不能超过 1000 个字符"}, status=413)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.sendto(text.encode("utf-8"), ("127.0.0.1", TEXT_UDP_PORT))
    STATE.text_messages += 1
    return web.json_response({"status": "已提交", "text": text}, status=202)


async def latest_diary(_request):
    entries = ROOT / "diary" / "entries"
    files = sorted(entries.glob("????-??-??.md"), reverse=True) if entries.exists() else []
    if not files:
        return web.json_response({"error": "还没有日记"}, status=404)
    path = files[0]
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        return web.json_response({"error": f"读取失败：{exc}"}, status=500)
    return web.json_response({"date": path.stem, "content": content},
                             headers={"Cache-Control": "no-store"})


async def generate_diary_handler(_request):
    """云机网页手动触发；实际生成仍调用根目录的跨平台实现。"""
    if STATE.diary_thread is not None and STATE.diary_thread.is_alive():
        return web.json_response({"error": "日记正在生成", "status": STATE.diary_status}, status=409)

    def worker():
        STATE.diary_status = "生成中"
        STATE.diary_error = ""
        try:
            from generate_diary import run
            code = run()
            if code == 0:
                STATE.diary_status = "生成成功"
            elif code == 2:
                STATE.diary_status = "没有互动记录"
            else:
                STATE.diary_status = f"生成失败（退出码 {code}）"
        except Exception as exc:
            STATE.diary_status = "生成失败"
            STATE.diary_error = f"{type(exc).__name__}: {exc}"
            print("[CloudBridge] diary failed:", STATE.diary_error, flush=True)

    STATE.diary_thread = threading.Thread(target=worker, name="cloud-diary", daemon=True)
    STATE.diary_thread.start()
    return web.json_response({"status": "日记生成任务已提交"}, status=202)


def _browser_audio_public_state():
    for path in (Path(TEXT_STATE_FILE_PATH), ROOT/"bombu_audio_state.json"):
        try:
            payload=json.loads(path.read_text(encoding="utf-8"));state=payload.get("state") or {}
            if path == Path(TEXT_STATE_FILE_PATH) and time.time() - float(payload.get("written_at") or 0.0) > 5.0:
                continue
            if state.get("asr_text") or path != Path(TEXT_STATE_FILE_PATH):
                return {"speech_detected":bool(state.get("speech_detected")),
                        "asr_text":str(state.get("asr_text") or "")[:500],
                        "keyword":str(state.get("keyword") or "none")}
        except (OSError,ValueError,TypeError,json.JSONDecodeError):
            continue
    return {"speech_detected":False,"asr_text":"","keyword":"none"}


async def status(_request):
    audio_public=_browser_audio_public_state()
    return web.json_response({"pipeline_status": STATE.pipeline_status, "pipeline_error": STATE.pipeline_error,
                              "browser_connected": STATE.browser_connected, "input_frames": STATE.frame_seq,
                              "output_frames": STATE.output_seq, "audio_packets": STATE.audio_packets,
                              "text_messages": STATE.text_messages,
                              "serial_lines": STATE.serial_lines,
                              "diary_status": STATE.diary_status,
                              "diary_error": STATE.diary_error,
                              "asr_service_status": STATE.asr_service_status,
                              "asr_service_error": STATE.asr_service_error,
                              "asr_service_checked_at": STATE.asr_service_checked_at,
                              **audio_public})


async def on_startup(_app):
    threading.Thread(target=_monitor_asr_service, name="asr-health", daemon=True).start()
    threading.Thread(target=_run_pipeline, name="bombu-pipeline", daemon=True).start()


app = web.Application(client_max_size=8 * 1024 * 1024)
app.router.add_get("/", index)
app.router.add_get("/ws", websocket_handler)
app.router.add_get("/vad-ws", vad_ws_proxy.handler)
app.router.add_get("/stream.mjpg", mjpeg_stream)
app.router.add_get("/frame.jpg", latest_frame)
app.router.add_get("/status", status)
app.router.add_post("/diary/generate", generate_diary_handler)
app.router.add_get("/diary/latest", latest_diary)
app.router.add_post("/dialog/text", text_dialog_handler)
app.on_startup.append(on_startup)

if __name__ == "__main__":
    print(f"[CloudBridge] http://{HOST}:{PORT}", flush=True)
    web.run_app(app, host=HOST, port=PORT, access_log=None)
