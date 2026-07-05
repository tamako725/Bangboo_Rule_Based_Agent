"""
从Espressif的package_esp32_index.json里，提取安装esp32:esp32平台所需的
全部Mac(Apple Silicon)对应工具下载链接，一次性看到完整清单，
避免被arduino-cli一个个卡住、要反复重试。

运行方式：
    python3 list_esp32_downloads.py

输出：每个需要下载的文件的URL和文件名，以及一段可以直接复制到终端执行的
批量下载命令(用curl，带自动重试)。
"""

import json
import urllib.request

INDEX_URL = "https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json"

# Mac芯片对应的host标识：
#   Apple Silicon(M系列芯片，比如你的M1 Pro) -> arm64-apple-darwin
#   Intel芯片                              -> x86_64-apple-darwin
TARGET_HOST = "arm64-apple-darwin"


def main():
    print("正在获取索引文件...")
    req = urllib.request.Request(INDEX_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)

    esp32_package = None
    for package in data.get("packages", []):
        if package.get("name") == "esp32":
            esp32_package = package
            break

    if esp32_package is None:
        print("没找到esp32这个package，索引文件结构可能变了，需要手动检查")
        return

    # platforms列表按版本从新到旧排列，第一个就是当前最新版本
    latest_platform = esp32_package["platforms"][0]
    print(f"当前最新平台版本: esp32 {latest_platform['version']}\n")

    needed = []

    # 1. 平台本身的zip包(这个不分host，所有平台通用)
    needed.append(("esp32-core(平台本身)", latest_platform["version"], latest_platform["url"]))

    # 2. 建立 (工具名, 版本) -> 完整工具定义 的索引，方便查找
    tools_index = {}
    for tool in esp32_package.get("tools", []):
        tools_index[(tool["name"], tool["version"])] = tool

    # 3. 对平台声明的每一个依赖，找到匹配Mac的下载链接
    for dep in latest_platform.get("toolsDependencies", []):
        key = (dep["name"], dep["version"])
        tool = tools_index.get(key)
        if tool is None:
            print(f"警告: 没找到 {dep['name']}@{dep['version']} 的工具定义，可能不需要额外下载")
            continue

        url = None
        if "systems" in tool:
            for system in tool["systems"]:
                if system.get("host") == TARGET_HOST:
                    url = system["url"]
                    break
        if url is None and "url" in tool:
            # 有些工具(比如目标芯片自己的库文件)不区分host，直接给一个通用链接
            url = tool["url"]

        if url is None:
            print(f"警告: {dep['name']}@{dep['version']} 没找到匹配Mac的下载链接，需要手动查")
            continue

        needed.append((dep["name"], dep["version"], url))

    print(f"\n共需要下载 {len(needed)} 个文件:\n")
    for name, version, url in needed:
        filename = url.split("/")[-1]
        print(f"{name}@{version}")
        print(f"  URL: {url}")
        print(f"  文件名: {filename}")
        print()

    print("=" * 60)
    print("批量下载命令(复制整段到终端执行，会依次下载到当前目录，自动重试)：")
    print("=" * 60)
    for name, version, url in needed:
        print(f"curl -L -O --retry 8 --retry-delay 3 --connect-timeout 20 '{url}'")


if __name__ == "__main__":
    main()