# macOS 多人配置与完整启动流程

这份说明面向个人合法预约。配置中的姓名、证件号、手机号、密码和
`totp_secret` 都必须只保存在仓库外的私密文件中。

## 先弄清两层列表

- 顶层 `appointments`：预约任务列表。每个条目有自己的日期、时间、校门、
  事由和校区；每个条目会独立登录一次。
- 条目内 `visitors`：这一条任务要预约的访客列表。程序会在同一登录会话中，
  按 YAML 顺序为每位访客分别保存、验证、提交。

两位访客不是一个原子批次。例如 A 已成功、B 失败时，A 不会回滚，B 后面的
访客也不会继续。此时不要直接重启程序；先在官方页面或 App 逐人检查结果，
确认没有预约或草稿后再决定是否重跑。

## 多人完整配置模板

下面只有占位符。复制到仓库外的私密 `config.yaml` 后再替换，不要把真实值
写回 Git 仓库。

```yaml
username: "REPLACE_WITH_STUDENT_ID"
password: "REPLACE_WITH_IAAA_PASSWORD"
phone: "REPLACE_WITH_STUDENT_PHONE"
bark: null

# 全自动必须为 true；secret 模式在本机即时计算手机令牌。
auto: true
confirm_real_submission: true
totp_mode: "secret"
totp_secret: "REPLACE_WITH_BASE32_TOTP_SECRET"

appointments:
  # 同一日期、时间、校门预约两位访客：一次登录，逐人独立提交。
  - yyrq: "REPLACE_WITH_YYYYMMDD"
    yyxm: "东南门"
    yysj: "10:00"
    yysy: "REPLACE_WITH_TRUTHFUL_REASON"
    mode: "燕园"
    visitors:
      - name: "REPLACE_WITH_VISITOR_A_NAME"
        id: "REPLACE_WITH_VISITOR_A_DOCUMENT_ID"
        phone: "REPLACE_WITH_VISITOR_A_PHONE"
      - name: "REPLACE_WITH_VISITOR_B_NAME"
        id: "REPLACE_WITH_VISITOR_B_DOCUMENT_ID"
        phone: "REPLACE_WITH_VISITOR_B_PHONE"

  # 若还要另一个日期、时间或校门，新增顶层条目；它会独立登录。
  - yyrq: "REPLACE_WITH_SECOND_YYYYMMDD"
    yyxm: "东侧门"
    yysj: "14:00"
    yysy: "REPLACE_WITH_SECOND_TRUTHFUL_REASON"
    mode: "燕园"
    visitors:
      - name: "REPLACE_WITH_VISITOR_C_NAME"
        id: "REPLACE_WITH_VISITOR_C_DOCUMENT_ID"
        phone: "REPLACE_WITH_VISITOR_C_PHONE"
```

字段关系：

| 层级 | 字段 | 含义 |
|---|---|---|
| 学生 | `username` / `password` | IAAA 学号与密码 |
| 学生 | `phone` | 预约发起人的联系电话 |
| 自动验证 | `auto: true` | 启用全自动验证码流程 |
| 安全闸 | `confirm_real_submission: true` | 明确授权 `--run` 进行真实写入 |
| 自动验证 | `totp_mode: "secret"` | 本地 TOTP 模式，不需要短信转发服务器 |
| 自动验证 | `totp_secret` | 手机令牌种子，等同密码级秘密 |
| 任务 | `yyrq` | `YYYYMMDD`，例如年份、月份和日期连续八位 |
| 任务 | `yyxm` / `mode` | 校门与所属校区必须匹配 |
| 任务 | `yysj` | `HH:MM`，24 小时制 |
| 任务 | `yysy` | 真实预约事由 |
| 访客 | `name` / `id` / `phone` | 每位访客的真实且已获授权的信息 |

不要把同一访客在同一任务中填写两次。若一次执行在保存草稿后报错或断网，
结果属于“可能已写入”，必须先查官方记录，不能根据终端最后一行盲目重跑。

## 一次性准备

在终端执行：

```bash
cd /ABSOLUTE/PATH/TO/PKU-Auto-Reservation

# 建立锁定环境；首次执行可能下载依赖。
uv sync --locked

# 先跑纯离线测试，不读取真实配置、不访问北大接口。
uv run --offline --locked python -m unittest discover -s tests -v

# 在仓库外创建私密配置。
mkdir -p "$HOME/.config/pku-auto-reservation"
chmod 700 "$HOME/.config/pku-auto-reservation"
cp config-sample.yaml "$HOME/.config/pku-auto-reservation/config.yaml"
chmod 600 "$HOME/.config/pku-auto-reservation/config.yaml"
open -e "$HOME/.config/pku-auto-reservation/config.yaml"
```

在打开的私密文件中填好配置并保存。不要修改仓库里的 `config-sample.yaml`。
安全模板中的 `confirm_real_submission` 默认为 `false`；先逐项核对日期、校门、
事由和所有访客，最后才在私密副本中改为 `true`。未开启时正式运行会在联网前拒绝。

保存后可先做一次纯本地预检：

```bash
uv run --offline --locked python main.py \
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
  --validate-only
```

`--offline` 只阻止 `uv` 下载依赖；它不是应用网络沙箱。不过
`--validate-only` 的代码路径保证不创建 `Session`、不登录、不发 Bark、不预约，
并按正式运行标准拒绝空任务、过期日期或未开启的真实提交安全闸。

## 正式预约前：真实 OTP 登录检查

本地预检通过后，只执行一次：

```bash
uv run --offline --locked --no-sync python main.py \
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
  --check-login
```

这一步会用真实账号、密码和 `totp_secret` 即时生成一个 OTP，完整走一次
IAAA → Portal → simso 登录链，然后立即退出。它不会调用 `saveSqxx`、
`sendEcyzCode` 或 `submitSqxx`。成功后不要在每次启动前重复检查；失败时根据
脱敏的 code/msg 排查时间同步或令牌绑定，不要循环或并发重试。

至此可安全验证的内容已经全部覆盖：依赖与代码、YAML 结构、TOTP secret 格式、
同日重复访客、日期/校门/时间以及真实登录。保存草稿、请求预约验证码和最终
提交都是有副作用的接口，不能在正式预约前做“假测试”。

## 正式启动命令

每次正式启动都在终端显式执行：

```bash
cd /ABSOLUTE/PATH/TO/PKU-Auto-Reservation
caffeinate -is uv run --offline --locked --no-sync python main.py \
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
  --run
```

只有私密配置已设置 `confirm_real_submission: true` 才能越过联网前安全闸。
正式模式会真实访问北大接口，并在预约开放时保存和提交，但不会再次做额外的
预登录，也不会自动重试或后台化。`--offline --no-sync` 只要求 uv 使用已准备好
的环境，不会阻止应用访问北大接口。

同一私密配置同一时间只允许一个进程。重复运行会在任何登录或预约请求前被
单实例锁拒绝。不同学生应使用不同的仓库外配置路径，不要把私密 YAML 放进仓库。

## 调度时间与退出

- 目标日期超过三天：进程保持运行，在目标日前三天 `08:00:01` 执行。
- 已进入三天开放窗口：启动后立即按配置顺序执行。
- 多条任务和多位访客都在单进程内串行处理，不会并发抢接口。
- 按 `Control-C` 可停止；终端窗口必须保持开启。
- 退出非零或网络中断不等于预约失败。只要可能已经调用保存/提交，就先查官方记录。

## MacBook 合盖能否继续

普通合盖不能作为可靠运行方式。Mac 进入睡眠后，Python 和
`schedule.run_pending()` 会暂停；开盖唤醒并不能保证补上错过的开放时刻。

正式命令使用 `caffeinate -is`，它能在进程运行期间防止开盖状态下的
闲置睡眠，并在接通电源时声明防系统睡眠；它不能可靠绕过普通合盖、低电量、
过热、主动睡眠、重启或断网。

可靠程度从高到低：

1. MacBook 开盖、持续接电、放在通风稳定的桌面、终端保持开启、网络稳定。
2. Apple 支持的 closed-display 模式：外接显示器、外接键鼠和电源都保持连接；
   显示器、扩展坞或电源断开仍可能睡眠。
3. 必须长期无人值守时，使用常开 Mac mini 或合规小主机。当前项目没有服务端
   幂等保护，不要配置 `launchd KeepAlive` 自动重启，否则可能重复提交。

Apple 参考：

- [让 Mac 进入睡眠或唤醒](https://support.apple.com/guide/mac-help/mh10330/mac)
- [合盖使用外接显示器的排查条件](https://support.apple.com/102501)
- [Apple 的 idle-sleep assertion 说明](https://developer.apple.com/documentation/iokit/kiopmassertiontypepreventuseridlesystemsleep)
- [`caffeinate` 对应的 Apple PowerManagement 源码](https://github.com/apple-oss-distributions/PowerManagement/blob/main/caffeinate/caffeinate.c)

需要核对当前防睡眠断言时，可只读执行：

```bash
pmset -g assertions
pmset -g batt
```

不要为了普通合盖运行去使用第三方“禁止合盖睡眠”补丁或未审查的电源设置。
