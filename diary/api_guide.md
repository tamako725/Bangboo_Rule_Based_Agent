# 硅基流动 Qwen-VL API 调用指南

本文说明如何通过硅基流动的 OpenAI 兼容接口调用 Qwen-VL（视觉语言）模型，完成图片理解任务。

## 1. 准备工作

### 获取并配置 API Key

不要将 API Key 直接写入代码或提交到 Git。建议通过环境变量配置：

```bash
export SILICONFLOW_API_KEY="sk-替换为你的API-Key"
```

检查变量是否存在，但不要打印完整密钥：

```bash
test -n "$SILICONFLOW_API_KEY" && echo "API Key 已配置" || echo "API Key 未配置"
```

### 安装 OpenAI Python SDK

```bash
python -m pip install openai
```

建议在虚拟环境中安装：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install openai
```

## 2. Python 调用示例

```python
import os
from openai import OpenAI


api_key = os.getenv("SILICONFLOW_API_KEY")
if not api_key:
    raise RuntimeError("请先设置 SILICONFLOW_API_KEY 环境变量")

client = OpenAI(
    api_key=api_key,
    base_url="https://api.siliconflow.cn/v1",
)

completion = client.chat.completions.create(
    model="Qwen/Qwen3-VL-8B-Instruct",
    messages=[
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": (
                            "https://help-static-aliyun-doc.aliyuncs.com/"
                            "file-manage-files/zh-CN/20241022/emyrja/"
                            "dog_and_girl.jpeg"
                        )
                    },
                },
                {
                    "type": "text",
                    "text": "图中描绘的是什么景象？",
                },
            ],
        }
    ],
    max_tokens=512,
    temperature=0.2,
)

print(completion.choices[0].message.content)
print(completion.usage)
```

关键配置：

- `base_url` 固定为 `https://api.siliconflow.cn/v1`。
- `model` 必须使用硅基流动模型列表返回的完整模型 ID。
- 图片和文字放在同一个 `user` 消息的 `content` 数组中。
- 图片项使用 `type: image_url`，文字项使用 `type: text`。

## 3. curl 调用示例

```bash
curl --request POST \
  --url "https://api.siliconflow.cn/v1/chat/completions" \
  --header "Authorization: Bearer $SILICONFLOW_API_KEY" \
  --header "Content-Type: application/json" \
  --data '{
    "model": "Qwen/Qwen3-VL-8B-Instruct",
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "image_url",
            "image_url": {
              "url": "https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20241022/emyrja/dog_and_girl.jpeg"
            }
          },
          {
            "type": "text",
            "text": "图中描绘的是什么景象？"
          }
        ]
      }
    ],
    "max_tokens": 512,
    "temperature": 0.2
  }'
```

## 4. 查询可用的 Qwen-VL 模型

账号可见的模型可能随平台更新而变化。调用前可以查询模型列表：

```bash
curl --silent --show-error \
  "https://api.siliconflow.cn/v1/models" \
  --header "Authorization: Bearer $SILICONFLOW_API_KEY"
```

本次验证时可见的对话类 Qwen3-VL 模型包括：

- `Qwen/Qwen3-VL-8B-Instruct`
- `Qwen/Qwen3-VL-8B-Thinking`
- `Qwen/Qwen3-VL-30B-A3B-Instruct`
- `Qwen/Qwen3-VL-30B-A3B-Thinking`
- `Qwen/Qwen3-VL-32B-Instruct`
- `Qwen/Qwen3-VL-32B-Thinking`

另有 Embedding 和 Reranker 模型，但它们不用于 `/chat/completions` 图片问答。

一般建议：

- 优先使用 `8B-Instruct` 做连通性测试，速度较快、成本较低。
- 复杂视觉推理可考虑 `Thinking` 或更大参数模型，但响应时间和费用通常更高。
- 不要假设模型名长期不变，应以 `/v1/models` 的实时结果为准。

## 5. 图片输入注意事项

- 公网 URL 必须能被硅基流动服务器访问，不能使用仅本机可见的路径，如 `/home/user/image.jpg`。
- 临时签名 URL 的有效期必须覆盖整个请求处理时间。
- 如果远程图片有防盗链、登录验证或访问频率限制，服务端可能无法下载。
- 图片越大、内容越复杂，输入 Token 和费用通常越高。
- 处理隐私图片前，应确认数据传输和平台使用方式满足业务合规要求。
- 如需传本地图片，应按平台支持的格式转换为 Base64 Data URL，或先上传到可访问的对象存储。

## 6. 代理与网络

本次测试环境设置了以下代理变量，并通过东京出口访问网络：

```text
ALL_PROXY=socks://127.0.0.1:7897/
```

当前 OpenAI SDK 所使用的 `httpx` 可能不接受 `socks://` 形式的代理地址，并报错：

```text
ValueError: Unknown scheme for proxy URL
```

如果无需代理，可以仅对当前终端会话清除代理变量：

```bash
unset ALL_PROXY all_proxy
unset HTTP_PROXY http_proxy
unset HTTPS_PROXY https_proxy
```

不要在程序中永久修改系统代理配置。若业务必须使用 SOCKS 代理，应安装相应 SOCKS 依赖，并按当前 SDK/httpx 版本支持的代理格式配置。

## 7. 常见错误排查

### `401 Unauthorized`

- 检查 `SILICONFLOW_API_KEY` 是否已配置。
- 检查 Key 是否失效、被删除或复制时包含空格、换行。
- 确认请求头格式为 `Authorization: Bearer <API-Key>`。

### `403 Forbidden`

- 检查账号是否有目标模型的调用权限。
- 检查余额、套餐、账号状态或模型服务是否受限。
- 保存响应中的请求 ID，提交给平台支持定位。

### `404` 或模型不存在

- 调用 `/v1/models` 获取当前完整模型 ID。
- 模型名区分大小写时，应完整复制返回的 `id`。

### 图片下载或解析失败

- 在无登录状态下测试图片 URL 是否可访问。
- 检查 URL 是否已过期、是否返回重定向或 HTML 错误页面。
- 检查图片格式是否受支持。

### TLS 或连接失败

- 检查代理变量和代理服务是否可用。
- 尝试在当前进程中临时清除代理后直连。
- 检查 DNS、证书、公司网络策略和防火墙。

## 8. 安全要求

- API Key 不得写入源码、Markdown、日志、截图或聊天消息。
- 将 `.env`、密钥 CSV 等文件加入 `.gitignore`，并限制文件权限。
- 生产环境应使用密钥管理服务或部署平台的 Secret 功能。
- 为不同环境和应用使用不同的 Key，方便撤销、审计与轮换。
- 一旦密钥在聊天、日志或 Git 历史中明文出现，应立即撤销并重新生成；仅删除消息或文件不能保证密钥未泄露。

## 9. 本次实测结果

本次使用 `Qwen/Qwen3-VL-8B-Instruct` 调用示例图片成功：

```text
HTTP 状态：200
输入 Token：2769
输出 Token：236
总 Token：3005
```

模型识别到一位女性和一只金毛犬在海滩上互动，背景为海洋及日出或日落场景。
