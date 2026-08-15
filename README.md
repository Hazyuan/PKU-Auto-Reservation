# 北京大学自动预约入校

鉴于暑假预约入校过于火爆，便有了这个小工具来提高成功率。

这个工具现已彻底自动化了所有网络请求，包括 2FA 验证。

## ✨ 功能

-   🤖 全自动/半自动预约入校申请，支持无额外服务器部署
-   👥 支持多个学生账号同时预约不同日期
-   📅 智能调度：超过三天提前预约，不足三天立即执行
-   ⏰ 自动定时提交申请，再无需上演速度与激情
-   📢 Bark 通知，支持每个学生独立的通知配置

## 🚀 安全上手教程

> [!CAUTION]
> 普通运行不是冒烟测试：配置中的预约一旦开放，程序会调用真实保存、验证码和提交接口。目前没有 dry-run 或幂等保护，请勿连续运行。

1. 安装锁定依赖并先跑纯离线测试：

    ```bash
    uv sync --locked
    uv run --offline --locked python -m unittest discover -s tests -v
    ```

2. 把安全模板复制到仓库外，并限制文件权限：

    ```bash
    mkdir -p "$HOME/.config/pku-auto-reservation"
    chmod 700 "$HOME/.config/pku-auto-reservation"
    cp config-sample.yaml "$HOME/.config/pku-auto-reservation/config.yaml"
    chmod 600 "$HOME/.config/pku-auto-reservation/config.yaml"
    ```

3. 只编辑私密副本。不要把真实学号、密码、TOTP secret、Bark key、手机号、证件号或访客信息写回仓库。

4. 如确有需要，可在账号本人授权后只做一次登录检查：

    ```bash
    uv run --locked python main.py \
      -f "$HOME/.config/pku-auto-reservation/config.yaml" \
      --check-login
    ```

   该命令会真实联网并消耗当前手机令牌，但不会保存或提交预约。不要循环、并发或反复探测。

5. 只有在逐项核对真实预约信息后，才运行正式任务：

    ```bash
    uv run --locked python main.py \
      -f "$HOME/.config/pku-auto-reservation/config.yaml"
    ```

程序支持以下命令行参数：

-   `-f <config_file>` 或 `--config <config_file>`：指定配置文件路径（默认：`config.yaml`）
-   `--check-login`：只执行一次登录链检查并立即退出，不安排或提交预约

示例：

```bash
# 纯离线回归，不需要真实配置
uv run --offline --locked python -m unittest discover -s tests -v

# 单次真实登录检查（会联网，但不预约）
uv run --locked python main.py -f /ABSOLUTE/PRIVATE/config.yaml --check-login

# 正式运行（会产生真实预约写操作）
uv run --locked python main.py -f /ABSOLUTE/PRIVATE/config.yaml
```

这使得你可以为不同学生创建单独的私密配置文件。不要为同一账号或同一预约并行启动多个进程。

## ⚙️ 配置说明

### 配置文件结构

示例参见 `config-sample.yaml`。该模板默认 `auto: false`、`appointments: []`，且不包含任何有效凭据；它故意不能直接完成真实预约。

### 字段说明

#### 学生信息

-   `username`: 学生学号（用于 IAAA 登录）
-   `password`: IAAA 密码
-   `phone`: 学生手机号
-   `bark`: （可选）Bark 通知 key
-   `auto`: 是否全自动化，true 为全自动，false 为半自动需要手动输入验证码
-   `totp_mode`: TOTP 验证模式，可选 `secret`（基于 TOTP 的验证码获取）和 `shortcut`（基于短信转发的验证码获取）
-   `totp_secret`: TOTP 密钥，当 `totp_mode` 为 `secret` 时需要配置此项，参见下文

#### 预约列表

每个预约包含：

-   `yyrq`: 预约日期，格式为 YYYYMMDD
-   `yyxm`: 预约校门
    -   燕园：西南门 / 西侧门 / 东侧门 / 东南门 / 小东门 / 南门 / 万柳 / 畅春新园
    -   新燕园：东门 / 南门
    -   燕东新园：燕东新园南门 / 燕东新园西门 / 燕东新园西南门
-   `yysj`: 预约时间，格式为 HH:MM
-   `yysy`: 预约原因
-   `mode`: 预约模式，可选 燕园 / 新燕园 / 燕东新园
-   `visitors`: 同一天的被预约人信息列表
    -   `name`: 姓名
    -   `id`: 身份证号
    -   `phone`: 手机号

## 🔄 调度逻辑

程序会自动为每个预约计算最佳执行时间：

-   **超过 3 天的预约**：在预约日期前 3 天的 8:00:01 自动执行
-   **不足 3 天的预约**：立即执行
-   **多个预约任务**：按配置中的顺序串行处理，避免同一预约者的并发冲突

## 👥 多学生支持

为了支持多个学生同时进行预约，推荐使用以下方法：

1. **为每个学生创建单独的配置文件**：

    - `student1.yaml`：只包含学生 1 的信息和预约
    - `student2.yaml`：只包含学生 2 的信息和预约

2. **分别运行多个进程**：
    ```bash
    uv run main.py -f student1.yaml
    uv run main.py -f student2.yaml
    ```

## 📢 通知功能

-   每个学生可以配置独立的 Bark 通知 key
-   支持预约启动、成功、失败等状态通知
-   如果学生没有配置 bark，则只在控制台输出日志

## 🤖 自动化输入验证码

> [!IMPORTANT]
> 自动化输入验证码需要设置 `config.yaml` 中的 `auto` 配置项为 `true`

### 基于 TOTP 的验证码获取（推荐）

这种方式和你使用北京大学 App 获得的手机令牌没有不同，只是我们需要进行一些操作以获得 TOTP 密钥，从而实现本地计算手机令牌。

TOTP 密钥的加密方式核心是基于一个 `totp_secret` 密钥来结合时间戳计算出一个 6 位数字的验证码，正常情况下这个密钥存在于你的北京大学 App 中，但是无法被获取，所以我们需要按照如下特殊流程来获得 TOTP 密钥。

1. 打开北京大学 App，进入 `我的 - 手机令牌`，点击 `解绑`

2. 解绑完毕后，用电脑打开 [我的门户](https://portal.pku.edu.cn/portal2017/#/setting)，点击 `绑定手机令牌App`。二维码内容形如 `otpauth://totp/iaaa.pku.edu.cn:<STUDENT_ID>?secret=<BASE32_TOTP_SECRET>&issuer=iaaa.pku.edu.cn`。只使用可信的本地工具解析，不要把二维码截图上传到公开网站、Issue 或聊天记录。

3. 将私密链接中的 `secret` 参数写入仓库外配置的 `totp_secret`，同时设置 `totp_mode: "secret"`。该值等同手机令牌种子，不得提交、截图或记录到日志。

4. 使用诸如 FreeOTP / Google Authenticator / Microsoft Authenticator 等支持 TOTP 的应用来扫码绑定，绑定成功后，即可正常使用。此时你这些 App 中的令牌就和北京大学 App 中的令牌完全一致了。

然后，你就可以直接使用这个密钥来实现本地计算手机令牌，并且自动化完成预约验证了。

### 基于短信转发的验证码获取

#### 基本流程

1.  本程序请求验证码时，会清空对应学生的验证码文件（如 `<STUDENT_ID>.txt`）
2.  手机收到短信后，自动发送 POST 请求到 HTTP 服务器（示例参见 `server.py`），示例请求体：
    ```json
    {
        "content": "【北京大学】您的验证码为：<SIX_DIGIT_CODE>，请在有效期内完成操作。",
        "id": "<STUDENT_ID>"
    }
    ```
3.  HTTP 服务器解析学号并将验证码写入对应的文件
4.  程序检测到对应学生的验证码文件有内容后，提取验证码并清空文件

由于作者设备所限，只给出 iOS 版本的方法。安卓的权限管理更为宽松，应当不难实现类似功能，参考 [这个项目](https://github.com/pppscn/SmsForwarder)。

> [!NOTE]
> 注意，彻底自动化需要 iOS 17 及以上版本，因为立即执行（而无需再手动点击）是 17 出的新功能。

**首先，请解绑手机北京大学 APP `我的 - 手机令牌`，因为按照这种方法，我们无法自动化获取 TOTP 令牌来完成验证，取而代之的是使用短信验证码。**

为了使得服务器获得短信验证码，我们需要使用 `快捷指令` 来将短信内容发送到服务器。

#### 示例自动化快捷指令

为避免在截图中暴露学号、服务器地址或验证码，本仓库不再内嵌带真实值的快捷指令截图。请使用下面的文字步骤，并让请求正文只包含协议要求的最少字段。

快捷指令各步骤搜索关键字：

1. 信息
2. 新建空白自动化
3. 设定变量
4. 获取 URL 内容

#### HTTP 服务器

`server.py` 仅是开发示例，当前固定 Authorization 值、监听范围、文件名处理和验证码日志/响应均不适合不可信网络。不要直接部署或暴露公网；先按 [SECURITY.md](./SECURITY.md) 完成加固。

对于 Nginx 服务器部署、SSL 证书自签与反向代理，超出了本仓库的范围，在此不再赘述。

#### 无额外服务器

如果你没有额外的服务器或者域名，那么也可以如下操作：

1. 确保零点的时候你的电脑和手机位于同一个局域网下（如果你连这个都无法确保，也可以通过 [Tailscale](https://tailscale.com/) 进行异地组网）并都保持开机
2. 修改 HTTP 服务器的侦听 Host 为 `0.0.0.0`
3. 在手机的自动化快捷指令上使用 `http://<你的电脑局域网 IP>:<端口>` 来访问电脑上的 HTTP 服务器并提交验证码

macOS 的局域网 IP 可以通过如下命令获取：

```bash
ifconfig | grep "inet " | grep -v 127.0.0.1 | awk '{print $2}'
```

Windows 的局域网 IP 可以通过如下命令获取：

```powershell
ipconfig | findstr IPv4
```

Ubuntu 的局域网 IP 可以通过如下命令获取：

```bash
hostname -I
```

假设获取到的电脑局域网 IP 为 `192.168.31.75`，那么示例代码如下：

`server.py`

```python
...
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
```

快捷指令使用局域网 HTTP 时，验证码、学号和鉴权值会以明文经过网络。只在受信任网络中使用，优先使用加密隧道，并且不要通过截图分享真实请求内容。

## ✋ 半自动化输入验证码

> [!IMPORTANT]
> 半自动化输入验证码需要设置 `config.yaml` 中的 `auto` 配置项为 `false`

半自动化输入验证码会在需要输入验证码时，调用 `input()` 函数来获取你手动输入的验证码。

如果你配置了 Bark，那么程序会尝试在需要输入验证码时提前半分钟通知你准备输入（不足半分钟则立即通知）。

## 📊 离线验证与维护

无需真实配置即可复现认证修复：

```bash
uv sync --locked
uv run --offline --locked python -m unittest discover -s tests -v
uv lock --check
git diff --check
```

测试覆盖 `otpCode` 字段、secret/shortcut 登录分支、缺失 secret 的联网前失败、六位码前导零、半自动模式变量，以及配置模板的安全默认值。

- 另一位 Agent 的完整复现、安全联网分层、页面与接口映射：[docs/AGENT_HANDOFF.md](./docs/AGENT_HANDOFF.md)
- 凭据、PII、日志与泄漏响应规则：[SECURITY.md](./SECURITY.md)

## ⚠️ 免责说明

1. 本项目仅提供自动预约入校申请功能，节省同学时间，让广大同学拥有与黄牛的一战之力。
2. 因网络环境问题，不保证申请成功。
3. 仅供学习交流使用，**申请信息如果与事实不符可能会带来不必要的麻烦**。
4. **本仓库严禁用于任何商业用途！！！**

## 📜 许可证

本项目以 [GNU GPLv3](./LICENSE) 许可证开源。
