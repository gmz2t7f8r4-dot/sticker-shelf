# 表情包小抽屉 · Sticker Shelf

> 一格放你自己表情包的小抽屉，和你的 AI（下面叫「小机」）一起用。
> 你上传、起名字、决定哪些小机能用；小机发 `[sticker:编号]`，你的聊天界面把它变成图；
> 你发的表情包，在交给小机之前变成【表情包：名字】——它看得懂你在用表情说什么。
>
> A drawer for your own stickers, shared with your AI companion. Upload them, name them, choose which ones your AI may use.
> Your AI sends `[sticker:id]`, your chat UI turns it into the image; the stickers you send reach the AI as their names,
> so it understands what you meant.

![预览 · Preview](docs/preview.png)

---

## 一、怎么跑 · Setup

需要电脑上有 **Python 3.9 以上**，不用装任何别的东西：
- **macOS**：系统自带。
- **Windows**：到 [python.org](https://www.python.org/downloads/) 下载安装，**安装第一屏记得勾上 “Add python.exe to PATH”**。

下载源码，双击 `run.command`（Mac，第一次可能要右键 → 打开）或 `run.bat`（Windows），
浏览器打开 **http://127.0.0.1:8767** 就是你的抽屉。关掉那个黑窗口就停了。

Download the source, double-click `run.command` (macOS) or `run.bat` (Windows), then open http://127.0.0.1:8767.
Python 3.9+ standard library only.

---

## 二、怎么用 · Using it

1. **上传**：点「选图片上传」，或者把图片拖进来（可以一次好几张）。支持 PNG / JPG / GIF / WebP，单张不超过 5 MB，最多 300 张。**GIF 原样保存，会动。**
2. **起名字**：小机**只靠名字**认表情包，看不到图。名字写成它表达的动作和情绪，2–10 个字最好，比如「委屈巴巴」「笑到打滚」「摸摸头」。图上有字幕就直接用字幕原话。点卡片上的名字随时可以改。
3. **小机能用**：每张卡片上有个开关。关掉的，小机看不到、也不会发；你自己照样能发。
4. **试一试**：页面最下面能贴一段小机的回复，预览它在聊天里的样子，也能看到小机每轮收到的表情包清单。

---

## 三、接到你的 AI 上 · Wiring it to your AI

这是给**自己搭了聊天前端 / 网关**的人用的。抽屉开着的时候，有三条接口：

```
GET  /stickers/context     每轮接在系统提示末尾：发表情包的规矩 + 小机能用的清单（编号＝名字）
POST /stickers/expand      {"text": "...", "role": "user" | "assistant"} → {"text": "..."}
                           聊天记录交给小机之前，每条过一遍
POST /stickers/normalize   {"text": "..."} → {"text": "..."}
                           小机的回复存下来之前过一遍
GET  /stickers/img/<编号>   图片本身
```

一轮对话大概是这样（Python 示例，别的语言同理）：

```python
import json, urllib.request

SHELF = "http://127.0.0.1:8767"

def shelf_get(path):
    with urllib.request.urlopen(SHELF + path) as response:
        return response.read().decode("utf-8")

def shelf_post(path, payload):
    request = urllib.request.Request(SHELF + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())["text"]

# 1. 系统提示末尾接上表情包清单
system_prompt = your_system_prompt + "\n\n" + shelf_get("/stickers/context")

# 2. 聊天记录里的表情包换成小机看得懂的样子
history = [{"role": m["role"], "content": shelf_post("/stickers/expand", {"text": m["content"], "role": m["role"]})}
           for m in history]

# 3. 照常调用你的模型，拿到回复后整理一下再存
reply = shelf_post("/stickers/normalize", {"text": reply})
```

**为什么这么设计：**
- 你发的表情包变成【表情包：名字】，小机才知道你在撒娇还是在生气；
- 小机**自己**发过的表情包保留 `[sticker:编号]` 原样——如果连它自己的也换成文字，它会开始学着写「【表情包：…】」这种字，而不是发真的表情包；
- 小机偶尔还是会把表情包写成文字、或者发完又念一遍名字，`normalize` 会把它们改回真表情包；
- 删掉的表情包在记录里变成【一张已删除的表情包】，小机不会再拿那个编号去发。

**在聊天界面里显示：** 把 `[sticker:编号]` 换成图片就行。抽屉自带一个小脚本，直接引用：

```html
<script src="http://127.0.0.1:8767/render.js"></script>
<script>
  // 文字按纯文本放进去，不会被注入 HTML
  StickerShelf.render(messageElement, messageText, "http://127.0.0.1:8767");
</script>
```

你自己发表情包时，消息内容写成 `[sticker:编号]` 就好（编号在每张卡片上，可以直接复制）。

> 这套是给自建前端用的。Claude 桌面 App 之类的官方聊天界面显示不了自定义图片，所以没有做成扩展。

---

## 四、自动起名（可选）· Auto names (optional)

不填名字时，可以让 Claude 看图起一个：

```
pip install anthropic
```

再设置环境变量 `ANTHROPIC_API_KEY`（或者用 `ant auth login` 登录过也行），重新打开抽屉，页面上会提示自动起名已开启。
默认用 `claude-opus-5-5`，想换别的模型设 `STICKER_LABEL_MODEL`。
GIF 只会被看到第一帧，动作在后面几帧才出现的，名字可能不准，点名字改一下就好。

没装、没设置也完全没关系，只是名字要自己填。

---

## 五、你的表情包放在哪 · Your data

全在 `data/` 里：`data/stickers.json`（名字和开关）和 `data/images/`（原图）。
它们只在你自己电脑上，不在这个仓库里（`.gitignore` 已经排除了）。换电脑时把整个 `data/` 拷过去就行。

测试：`python -m unittest discover tests`

---

## 六、放在自己的服务器上 · Self-hosting

> 本分支在原作者 [Monagwd/sticker-shelf](https://github.com/Monagwd/sticker-shelf) 的基础上做了云端化改动：登录、只读 MCP、容器部署三部分由 DeepSeek Harness 的 DeepSeek 模型编写；原作者的代码和 PolyForm 非商业许可原样保留。

加了三样，方便放到一台公网服务器上给自己用：

1. **登录密码**：设了 `SHELF_PASSWORD_SHA256` 后，网页和上传/改名/删除接口都要先登录；登录状态保持 30 天，登录失败按 IP 限次。
2. **只读 MCP**：`/mcp` 走 Streamable HTTP（JSON-RPC 2.0），要 `Authorization: Bearer <你的 token>`；工具 `list_stickers`、`get_sticker`。
3. **数据目录可配置**：`STICKER_DATA_DIR` 指到持久卷，重新部署不丢表情包。

**有意不加锁的地方**：`/stickers/img/<编号>` 不要求登录也不要求 token——聊天客户端显示图片时带不上凭据，加了锁图就成了灰块。编号是随机 10 位，别人猜不到；但拿到链接的人能看，自己权衡。

### 环境变量

| 变量 | 作用 |
|---|---|
| `SHELF_PASSWORD_SHA256` | 登录密码的 sha256（十六进制）。生成：`printf '%s' '你的密码' \| sha256sum` |
| `SHELF_SESSION_SECRET` | 登录 cookie 的签名密钥，一串长随机字符 |
| `SHELF_MCP_TOKEN` | `/mcp` 的 Bearer token |
| `SHELF_PUBLIC_BASE` | 对外网址，例如 `https://你的域名`（MCP 返回的图片地址用它拼） |
| `STICKER_DATA_DIR` | 数据目录，Docker 里用 `/data` |
| `SHELF_PORT` | 监听端口，默认 `8767` |

### Docker

```bash
docker build -t sticker-shelf .
docker run -d --name sticker-shelf -p 8767:8767 \
  -v sticker-shelf-data:/data \
  --env-file .env \
  sticker-shelf
```

`.env` 里放上面那些变量。容器以非 root 用户运行，入口脚本会先把 `/data` 的属主改好再降权。

### 健康检查

`GET /health` 返回 `{"ok": true}`。

### MCP 客户端怎么连

- 地址：`https://你的域名/mcp`
- 传输：Streamable HTTP
- 请求头：`Authorization: Bearer <你的 token>`
- 工具：`list_stickers`（编号、名字、图片地址）、`get_sticker`（按编号取一张）

---

## 许可 · License

程序代码采用 **PolyForm Noncommercial License 1.0.0**（见 [LICENSE](LICENSE)）：可以用、可以改、可以分享，**不能商用**。
你上传的表情包是你自己的，不在这个仓库里，也不受本许可约束——发到网上之前，记得表情包图片多半有原作者。

Program code is licensed under the PolyForm Noncommercial License 1.0.0. The stickers you upload stay on your machine and are yours.
