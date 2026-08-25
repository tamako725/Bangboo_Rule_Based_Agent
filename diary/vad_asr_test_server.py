"""Independent guided VAD/ASR calibration page on port 6006."""
import os
CPU_THREADS = max(1, int(os.environ.get("BOMBU_CPU_THREADS", "2")))
for _key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_key] = str(CPU_THREADS)

import asyncio
import json
import tempfile
import time
import uuid
import wave
from pathlib import Path
import numpy as np
import torch
from aiohttp import WSMsgType, web
from funasr import AutoModel
from silero_vad import load_silero_vad
from keyword_normalizer import normalize_keywords
from hotword_asr_engine import _align_floating_module_inputs

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("BOMBU_VAD_TEST_HOST", "0.0.0.0")
PORT = int(os.environ.get("BOMBU_VAD_TEST_PORT", "6006"))
RATE, FRAME = 16000, 512
PRE_ROLL_FRAMES = max(1, round(0.5 / (FRAME / RATE)))
ONLINE_CACHE = Path(os.environ.get("BOMBU_STREAM_ASR_MODEL_DIR", str(Path.home() / ".cache/modelscope/hub/models/iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online")))
HOTWORD_CACHE = Path(os.environ.get("BOMBU_HOTWORD_ASR_MODEL_DIR", str(Path.home() / ".cache/modelscope/hub/models/iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch")))
HOTWORDS = os.environ.get("BOMBU_ASR_HOTWORDS", "邦布 伊埃斯")
ONLINE_DEVICE = os.environ.get("BOMBU_STREAM_ASR_DEVICE", "cpu")
HOTWORD_DEVICE = os.environ.get("BOMBU_HOTWORD_ASR_DEVICE", "cpu")
HOTWORD_PRECISION = os.environ.get("BOMBU_HOTWORD_ASR_PRECISION", "fp32").lower()
STREAM_CHUNK_SAMPLES = 9600
OUT = ROOT/"diary"/"vad_asr_calibration"
MODELS = {"ready": False, "error": "", "vad": None, "stream_asr": None, "hotword_asr": None}
ASR_LOCK = asyncio.Lock()
STREAM_LOCK = asyncio.Lock()
STATE_PATH = ROOT/"bombu_audio_state.json"
EVENT_COUNTERS = {"loud_noise": 0, "keyword_just_detected": 0,
                  "command_stop_just_detected": 0, "environmental_play_just_detected": 0}

def publish_audio_state(speech_detected=False, asr_text="", keyword="none"):
    if keyword != "none":
        EVENT_COUNTERS["keyword_just_detected"] += 1
    payload = {"state": {
        "speech_detected": bool(speech_detected),
        "speech_directed_to_robot": "unknown",
        "asr_text": str(asr_text or "")[:500],
        "speech_emotion": "unknown", "keyword": keyword,
        "beat_detected": False, "semantic_intent": "unknown",
        "semantic_intent_confidence": 0.0,
    }, "event_counters": EVENT_COUNTERS, "written_at": time.time()}
    fd, temporary = tempfile.mkstemp(dir=STATE_PATH.parent,
                                     prefix=".guided_asr_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        os.replace(temporary, STATE_PATH)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)

def clamp(x, low, high):
    return max(low, min(high, x))

def load_models():
    for path, name in ((ONLINE_CACHE, "流式Paraformer"), (HOTWORD_CACHE, "SeACo热词")):
        if not (path / "model.pt").is_file():
            raise FileNotFoundError(f"{name}本地缓存不存在: {path}")
    if HOTWORD_PRECISION not in {"fp32", "bf16"}:
        raise ValueError("BOMBU_HOTWORD_ASR_PRECISION must be fp32 or bf16")
    if HOTWORD_PRECISION == "bf16" and (not torch.cuda.is_available() or not torch.cuda.is_bf16_supported()):
        raise RuntimeError("Configured CUDA device does not support BF16")
    MODELS["vad"] = load_silero_vad()
    MODELS["stream_asr"] = AutoModel(model=str(ONLINE_CACHE), device=ONLINE_DEVICE, disable_update=True)
    MODELS["hotword_asr"] = AutoModel(model=str(HOTWORD_CACHE), device=HOTWORD_DEVICE, disable_update=True, bf16=HOTWORD_PRECISION == "bf16")
    if HOTWORD_PRECISION == "bf16":
        MODELS["bf16_handles"] = _align_floating_module_inputs(MODELS["hotword_asr"].model, torch.bfloat16)
    MODELS["ready"] = True
    print(f"[VAD-ASR-Test] online={ONLINE_DEVICE} seaco={HOTWORD_DEVICE}/{HOTWORD_PRECISION}", flush=True)

def clean_paraformer_text(text):
    return str(text or "").replace(" ", "").strip()

def transcribe(audio):
    result = MODELS["hotword_asr"].generate(input=audio, cache={}, language="zh",
                                             use_itn=True, hotword=HOTWORDS)
    raw = result[0].get("text", "") if result else ""
    return clean_paraformer_text(raw), raw

def stream_transcribe(audio, cache):
    result = MODELS["stream_asr"].generate(
        input=audio, cache=cache, is_final=False, chunk_size=[0, 10, 5],
        encoder_chunk_look_back=4, decoder_chunk_look_back=1, language="zh")
    raw = result[0].get("text", "") if result else ""
    return clean_paraformer_text(raw)

def persist(item):
    item = dict(item)
    audio = np.asarray(item.pop("_audio"), np.float32)
    OUT.mkdir(parents=True, exist_ok=True)
    wav_name = item["segment_id"]+".wav"
    with wave.open(str(OUT/wav_name), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(audio, -1, 1)*32767).astype("<i2").tobytes())
    saved = {**item, "approved_at": time.time(), "wav_file": wav_name}
    with (OUT/"approved_history.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(saved, ensure_ascii=False)+"\n")
    tmp = OUT/"approved_config.tmp"
    tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, OUT/"approved_config.json")
    return saved

def record_observation(item):
    """Save every utterance for keyword regression without approving VAD config."""
    item = dict(item)
    audio = np.asarray(item.pop("_audio"), np.float32)
    sample_dir = OUT / "keyword_samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    wav_name = item["segment_id"] + ".wav"
    with wave.open(str(sample_dir / wav_name), "wb") as stream:
        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(RATE)
        stream.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    saved = {**item, "recorded_at": time.time(), "wav_file": wav_name}
    with (sample_dir / "observations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(saved, ensure_ascii=False) + "\n")
    return saved

class Session:
    def __init__(self, ws):
        self.ws, self.pending = ws, np.empty(0, np.float32)
        self.vth, self.rth, self.noise = .45, .006, 0.
        self.phase, self.cal = "calibrating", []
        self.phase_at = self.adjust_at = time.monotonic()
        self.hits = self.silent = 0
        self.frames, self.adjustments, self.last = [], [], None
        self.preroll = []
        self.stream_cache, self.stream_buffer, self.partial_text = {}, np.empty(0, np.float32), ""
        self.maxr = self.maxv = self.vsum = 0.; self.count = 0; self.meter_at = 0.
        MODELS["vad"].reset_states()

    async def send(self, kind, **data):
        await self.ws.send_json({"type": kind, **data})

    async def guide(self, level, text):
        await self.send("guide", level=level, text=text,
                        vad_threshold=round(self.vth, 3), rms_threshold=round(self.rth, 6))

    def reset(self):
        self.phase = "waiting"; self.phase_at = self.adjust_at = time.monotonic()
        self.hits = self.silent = 0; self.frames = []
        self.preroll = []
        self.stream_cache, self.stream_buffer, self.partial_text = {}, np.empty(0, np.float32), ""
        self.maxr = self.maxv = self.vsum = 0.; self.count = 0
        MODELS["vad"].reset_states()

    async def samples(self, data):
        self.pending = np.concatenate((self.pending, data))
        while len(self.pending) >= FRAME:
            frame, self.pending = self.pending[:FRAME].copy(), self.pending[FRAME:]
            await self.one(frame)

    async def one(self, frame):
        now = time.monotonic()
        rms = float(np.sqrt(np.mean(frame.astype(np.float64)**2)))
        vad = float(MODELS["vad"](torch.from_numpy(frame), RATE).item())
        if self.phase == "calibrating":
            self.cal.append(rms)
            await self.meter(rms, vad)
            if now-self.phase_at >= 2.5:
                self.noise = float(np.median(self.cal or [0]))
                self.rth = clamp(self.noise*2.5, .002, .03)
                self.reset()
                await self.guide("speak", "校准完成。请用正常音量说一句约5秒的话。")
            return
        if self.phase in ("recognizing", "result"):
            return
        self.maxr=max(self.maxr,rms); self.maxv=max(self.maxv,vad); self.vsum+=vad; self.count+=1
        await self.meter(rms, vad)
        start = vad >= self.vth and rms >= self.rth
        continuing = vad >= clamp(self.vth-.12, .08, .9)
        if self.phase == "waiting":
            # VAD intentionally needs consecutive hits. Keep the preceding
            # 0.5 s so that a short name at the beginning is not clipped.
            self.preroll.append(frame.copy())
            self.preroll = self.preroll[-PRE_ROLL_FRAMES:]
            self.hits = self.hits+1 if start else 0
            if self.hits >= 2:
                captured = list(self.preroll)
                initial_audio = np.concatenate(captured)
                self.phase, self.phase_at, self.frames, self.silent = "speaking", now, captured, 0
                self.stream_cache, self.stream_buffer, self.partial_text = {}, initial_audio, ""
                publish_audio_state(speech_detected=True)
                await self.guide("listening", "检测到声音，正在聆听。说完后请自然停顿。")
            elif now-self.adjust_at >= 6:
                old=[self.vth,self.rth]; self.vth=clamp(self.vth-.06,.15,.85); self.rth=clamp(self.rth*.78,.0008,.03)
                self.adjust_at=now; self.adjustments.append({"reason":"not_detected","from":old,"to":[self.vth,self.rth]})
                await self.guide("louder", "还没有稳定检测到声音。请靠近麦克风并大声再说一次；门槛已自动降低。")
            return
        self.frames.append(frame)
        self.stream_buffer = np.concatenate((self.stream_buffer, frame))
        if len(self.stream_buffer) >= STREAM_CHUNK_SAMPLES:
            chunk, self.stream_buffer = self.stream_buffer[:STREAM_CHUNK_SAMPLES].copy(), self.stream_buffer[STREAM_CHUNK_SAMPLES:]
            try:
                async with STREAM_LOCK:
                    piece = await asyncio.to_thread(stream_transcribe, chunk, self.stream_cache)
                if piece:
                    self.partial_text += piece
                    await self.send("partial", text=self.partial_text)
            except Exception as exc:
                await self.send("partial_error", text=f"流式识别暂时失败: {type(exc).__name__}: {exc}")
        self.silent = 0 if continuing else self.silent+1
        duration = now-self.phase_at
        if duration >= 7 and now-self.adjust_at >= 1:
            old=[self.vth,self.rth]; self.vth=clamp(self.vth+.06,.15,.88); self.rth=clamp(self.rth*1.12,.0008,.04)
            self.adjust_at=now; self.adjustments.append({"reason":"listening_too_long","from":old,"to":[self.vth,self.rth]})
            await self.guide("warning", "聆听已超过常见句长，门槛已提高。请停止说话并保持安静。")
        if self.silent >= round(.8/(FRAME/RATE)):
            await self.finish(False)
        elif duration >= 10:
            await self.finish(True)

    async def meter(self, rms, vad):
        now=time.monotonic()
        if now-self.meter_at >= .12:
            self.meter_at=now
            await self.send("meter", phase=self.phase, rms=round(rms,6), vad=round(vad,4),
                            vad_threshold=round(self.vth,3), rms_threshold=round(self.rth,6))

    async def finish(self, forced):
        self.phase="recognizing"; audio=np.concatenate(self.frames)
        await self.guide("recognizing", "切段完成，正在运行SeACo热词最终识别……")
        try:
            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()
                torch.cuda.synchronize()
            asr_started = time.perf_counter()
            async with ASR_LOCK:
                text,raw=await asyncio.to_thread(transcribe,audio)
            if torch.cuda.is_available():
                torch.cuda.synchronize()
            asr_seconds = time.perf_counter() - asr_started
            audio_seconds = len(audio) / RATE
            gpu_allocated_mb = round(torch.cuda.memory_allocated() / 1024**2, 2) if torch.cuda.is_available() else 0.0
            gpu_reserved_mb = round(torch.cuda.memory_reserved() / 1024**2, 2) if torch.cuda.is_available() else 0.0
            gpu_peak_mb = round(torch.cuda.max_memory_allocated() / 1024**2, 2) if torch.cuda.is_available() else 0.0
            print(f"[ASR-Metrics] audio={audio_seconds:.3f}s final={asr_seconds:.3f}s rtf={asr_seconds/max(audio_seconds, 1e-6):.4f} gpu_allocated={gpu_allocated_mb:.2f}MiB gpu_reserved={gpu_reserved_mb:.2f}MiB gpu_peak={gpu_peak_mb:.2f}MiB", flush=True)
            original_text = text
            text, keyword = normalize_keywords(text)
            self.last={"segment_id":time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6],
                       "text":text,"asr_text_original":original_text,"raw_text":raw,"streaming_text":self.partial_text,"keyword":keyword,"duration_seconds":round(audio_seconds,3),
                       "asr_final_seconds":round(asr_seconds,4),"asr_rtf":round(asr_seconds/max(audio_seconds,1e-6),4),
                       "gpu_allocated_mb":gpu_allocated_mb,"gpu_reserved_mb":gpu_reserved_mb,"gpu_peak_mb":gpu_peak_mb,
                       "forced_end":forced,"vad_threshold":round(self.vth,3),
                       "rms_threshold":round(self.rth,6),"noise_rms":round(self.noise,6),
                       "max_rms":round(self.maxr,6),"max_vad":round(self.maxv,4),
                       "mean_vad":round(self.vsum/max(1,self.count),4),
                       "adjustments":list(self.adjustments),"_audio":audio}
            await asyncio.to_thread(record_observation, self.last)
            self.phase="result"
            publish_audio_state(asr_text=text, keyword=keyword)
            await self.send("result", **{k:v for k,v in self.last.items() if k!="_audio"})
        except Exception as e:
            self.reset(); await self.guide("error",f"ASR失败: {type(e).__name__}: {e}")

    async def command(self, cmd):
        if cmd=="approve" and self.last:
            saved=await asyncio.to_thread(persist,self.last)
            self.last=None; self.adjustments=[]; self.reset()
            await self.send("approved", config=saved)
            await self.guide("speak","参数与WAV已记录。可以继续说下一句话验证。")
        elif cmd in ("retry", "continue"):
            self.last=None; self.reset()
            if cmd == "continue":
                await self.guide("speak", "已自动继续。请说下一句话。")
            else:
                await self.guide("speak","本次未采用。请再说一句，系统会继续自动调节。")

HTML=r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VAD / ASR 引导校准</title><style>
:root{color-scheme:dark;--bg:#08111d;--card:#111e2e;--line:#28415d;--blue:#56a8ff;--green:#45d483}*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at top,#173354,#08111d 48%);color:#eef6ff;font:16px system-ui}.wrap{max-width:900px;margin:auto;padding:28px 18px}.top{display:flex;justify-content:space-between;gap:15px;align-items:center}.muted{color:#9eb2c9}.card{background:#111e2ef2;border:1px solid var(--line);border-radius:18px;padding:20px;margin-top:16px}.guide{font-size:22px;line-height:1.55;min-height:70px}.state{padding:6px 11px;border-radius:999px;background:#21354a}.meters{display:grid;grid-template-columns:1fr 1fr;gap:16px}.meter{height:16px;background:#07101b;border-radius:99px;overflow:hidden;margin:9px 0}.fill{height:100%;width:0;background:linear-gradient(90deg,var(--blue),var(--green));transition:width .12s}.numbers{display:flex;justify-content:space-between;font-variant-numeric:tabular-nums}.result{font-size:25px;min-height:48px}.params{white-space:pre-wrap;color:#bcd0e4;font:14px ui-monospace}.buttons{display:flex;gap:12px;flex-wrap:wrap;margin-top:16px}button{border:0;border-radius:11px;padding:12px 18px;font-weight:750;font-size:16px;background:var(--blue);color:#06111d}button.approve{background:var(--green)}button.retry{background:#31465d;color:white}button:disabled{opacity:.4}.log{max-height:180px;overflow:auto;font-size:13px;color:#a9bdd2}.log div{padding:5px;border-bottom:1px solid #ffffff0b}@media(max-width:650px){.meters{grid-template-columns:1fr}.top{flex-direction:column;align-items:flex-start}}</style></head><body><div class="wrap">
<div class="top"><div><h1>VAD / ASR 引导校准</h1><div class="muted">独立链路 · 16kHz原始单声道 · SenseVoice</div></div><span id="conn" class="state">尚未开始</span></div>
<div class="card"><div id="guide" class="guide">点击开始，先保持安静2.5秒，再按提示说话。</div><div class="buttons"><button id="start">开始校准</button><button id="stop" class="retry" disabled>停止</button></div></div>
<div class="card meters"><div><div class="numbers"><b>麦克风音量 RMS</b><span id="rt">0</span></div><div class="meter"><div id="rf" class="fill"></div></div><span class="muted">门槛 <i id="rth">-</i></span></div><div><div class="numbers"><b>Silero人声概率</b><span id="vt">0</span></div><div class="meter"><div id="vf" class="fill"></div></div><span class="muted">门槛 <i id="vth">-</i></span></div></div>
<div class="card"><h2>识别结果</h2><div id="result" class="result muted">等待完成一句话……</div><div id="params" class="params"></div><div class="buttons"><button id="approve" class="approve" disabled>认可并记录参数</button><button id="retry" class="retry" disabled>不认可，继续调节</button></div></div><div class="card"><b>引导与调节记录</b><div id="log" class="log"></div></div></div>
<script>let ws,ctx,stream,src,proc,gain,send=false;const $=x=>document.getElementById(x);function log(s){let d=document.createElement("div");d.textContent=new Date().toLocaleTimeString()+" · "+s;$("log").prepend(d)}function ds(a,s,d){let n=Math.floor(a.length*d/s),o=new Float32Array(n),r=s/d;for(let i=0;i<n;i++){let x=Math.floor(i*r),y=Math.min(a.length,Math.floor((i+1)*r)),z=0;for(let j=x;j<y;j++)z+=a[j];o[i]=z/Math.max(1,y-x)}return o}function th(m){if(m.vad_threshold!=null)$("vth").textContent=m.vad_threshold;if(m.rms_threshold!=null)$("rth").textContent=m.rms_threshold}function stop(){send=false;if(proc)proc.disconnect();if(src)src.disconnect();if(gain)gain.disconnect();if(ctx)ctx.close();if(stream)stream.getTracks().forEach(t=>t.stop());if(ws)ws.close();$("conn").textContent="已停止";$("start").disabled=false;$("stop").disabled=true}async function start(){try{$("start").disabled=true;$("conn").textContent="连接中";ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/ws");ws.onmessage=e=>{let m=JSON.parse(e.data);th(m);if(m.type==="ready"){send=true;$("guide").textContent=m.text;log(m.text)}else if(m.type==="meter"){$("rt").textContent=m.rms.toFixed(5);$("vt").textContent=m.vad.toFixed(3);$("rf").style.width=Math.min(100,m.rms/.04*100)+"%";$("vf").style.width=m.vad*100+"%";$("conn").textContent={calibrating:"校准底噪",waiting:"等待说话",speaking:"正在聆听",recognizing:"正在识别",result:"等待确认"}[m.phase]}else if(m.type==="guide"){$("guide").textContent=m.text;log(m.text);send=m.level!=="recognizing"}else if(m.type==="result"){send=false;$("result").classList.remove("muted");$("result").textContent=m.text||"（没有识别出文字）";$("params").textContent=`时长 ${m.duration_seconds}s · 强制结束 ${m.forced_end?"是":"否"}\nVAD门槛 ${m.vad_threshold} · RMS门槛 ${m.rms_threshold}\n最大VAD ${m.max_vad} · 最大RMS ${m.max_rms} · 底噪 ${m.noise_rms}`;$("approve").disabled=$("retry").disabled=false}else if(m.type==="approved"){$("approve").disabled=$("retry").disabled=true;$("result").textContent="参数和WAV已记录";send=true;log("认可参数已持久保存")}};await new Promise((ok,bad)=>{ws.onopen=ok;ws.onerror=()=>bad(Error("WebSocket连接失败"))});stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:false,noiseSuppression:false,autoGainControl:false}});ctx=new AudioContext();src=ctx.createMediaStreamSource(stream);proc=ctx.createScriptProcessor(2048,1,1);gain=ctx.createGain();gain.gain.value=0;proc.onaudioprocess=e=>{if(send&&ws.readyState===1)ws.send(ds(e.inputBuffer.getChannelData(0),ctx.sampleRate,16000).buffer)};src.connect(proc);proc.connect(gain);gain.connect(ctx.destination);$("stop").disabled=false}catch(e){alert(e.message);stop()}}$("start").onclick=start;$("stop").onclick=stop;$("approve").onclick=()=>{ws.send(JSON.stringify({type:"approve"}));$("approve").disabled=$("retry").disabled=true};$("retry").onclick=()=>{ws.send(JSON.stringify({type:"retry"}));$("approve").disabled=$("retry").disabled=true;$("result").textContent="等待下一句话……";send=true};</script></body></html>'''

async def index(_):
    return web.Response(text=HTML, content_type="text/html", headers={"Cache-Control":"no-store"})

async def health(_):
    return web.json_response({"ready":MODELS["ready"],"error":MODELS["error"],"stream_asr_cache":str(ONLINE_CACHE),"hotword_asr_cache":str(HOTWORD_CACHE),"hotwords":HOTWORDS,
                              "approved_config":(OUT/"approved_config.json").exists()})

async def websocket(request):
    ws=web.WebSocketResponse(max_msg_size=2*1024*1024); await ws.prepare(request)
    if not MODELS["ready"]:
        await ws.send_json({"type":"guide","level":"error","text":MODELS["error"] or "模型仍在加载"}); await ws.close(); return ws
    session=Session(ws); await session.send("ready",text="请保持安静2.5秒，正在测量环境底噪。")
    async for msg in ws:
        if msg.type==WSMsgType.BINARY and msg.data:
            data=np.frombuffer(msg.data,dtype="<f4")
            if np.isfinite(data).all(): await session.samples(data)
        elif msg.type==WSMsgType.TEXT:
            try: await session.command(json.loads(msg.data).get("type"))
            except (json.JSONDecodeError,AttributeError): pass
    publish_audio_state()
    return ws

async def startup(_):
    try: await asyncio.to_thread(load_models)
    except Exception as e:
        MODELS["error"]=f"{type(e).__name__}: {e}"; print("[VAD-ASR-Test]",MODELS["error"],flush=True)

app=web.Application(client_max_size=2*1024*1024)
app.router.add_get("/",index); app.router.add_get("/health",health); app.router.add_get("/ws",websocket)
app.on_startup.append(startup)
if __name__=="__main__":
    print(f"[VAD-ASR-Test] http://{HOST}:{PORT}",flush=True)
    web.run_app(app,host=HOST,port=PORT,access_log=None)
