"""Same-origin WebSocket relay from the 6008 page to local guided VAD service."""
import asyncio
from aiohttp import ClientSession, WSMsgType, web

UPSTREAM = "http://127.0.0.1:6006/ws"

async def handler(request):
    client = web.WebSocketResponse(max_msg_size=2*1024*1024)
    await client.prepare(request)
    session = ClientSession()
    try:
        upstream = await session.ws_connect(UPSTREAM, max_msg_size=2*1024*1024)
    except Exception as exc:
        await client.send_json({"type":"guide","level":"error",
                                "text":f"连接本地VAD服务失败: {type(exc).__name__}: {exc}"})
        await client.close()
        await session.close()
        return client

    async def client_to_upstream():
        async for msg in client:
            if msg.type == WSMsgType.BINARY:
                await upstream.send_bytes(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await upstream.send_str(msg.data)
            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break

    async def upstream_to_client():
        async for msg in upstream:
            if msg.type == WSMsgType.BINARY:
                await client.send_bytes(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await client.send_str(msg.data)
            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break

    tasks = [asyncio.create_task(client_to_upstream()),
             asyncio.create_task(upstream_to_client())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.gather(*done, return_exceptions=True)
    finally:
        await upstream.close()
        await session.close()
        await client.close()
    return client
