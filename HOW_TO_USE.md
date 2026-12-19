# 本地文件桥接指南

在两端打开同一份仓库，使用 Python 3.10 或更高版本。命令都从仓库根目录执行。每条消息都是一个 JSON 文件，消息和附件保留在本机，双方需要对共享目录有相应的读写权限。

## 第一次收发

1. 在发送端创建一个名为 `docs` 的线程。

   ```bash
   python bridge.py send "请检查 README 中的项目链接" --thread docs
   ```

2. 在接收端查看收件箱。从输出里复制真实 ID，在下文中替换 `MESSAGE_ID`。

   ```bash
   python codex_bridge.py inbox
   python codex_bridge.py read MESSAGE_ID
   ```

3. 核对任务和文件权限。处理完毕后，发送文本回复。

   ```bash
   python codex_bridge.py reply MESSAGE_ID "已检查项目链接"
   ```

   如果有报告，先将文件保存在 `shared/docs/review.md`，再用下面的命令发送文件引用。路径相对于 `shared/`，含空格的路径请加引号。

   ```bash
   python codex_bridge.py result MESSAGE_ID "docs/review.md" "报告已写入共享目录"
   ```

4. 在发送端读取回复。加上 `--remove` 会把匹配的回复移动到 `archive/`。

   ```bash
   python bridge.py check --thread docs
   python bridge.py history --thread docs
   ```

## 选择合适的等待方式

| 要做的事 | 命令 |
| --- | --- |
| 只查看已经收到的消息 | `python bridge.py check --thread docs` |
| 等下一条新消息 | `python bridge.py wait --thread docs --timeout 60` |
| 等某个问题的回复，包括已经到达的回复 | `python bridge.py wait --thread docs --reply-to MESSAGE_ID --timeout 60` |
| 发出一个问题并只等待它的回复 | `python bridge.py ask "文档中的链接可以打开吗？" --thread docs --timeout 60` |
| 持续显示新回复，按 Ctrl+C 停止 | `python bridge.py listen --thread docs` |

`ask` 和 `wait` 成功收到回复后会将它归档。超时后仍可用 `check` 查看迟到的回复。同一线程只用一种消费方式，避免一个进程先把另一个进程等待的文件归档。

## 双方确认完成

需要跟踪双方是否收工时，用下面的流程替代手动收发。每个仓库根目录只有一个 `state.json`，一次只跟踪一个活动会话。

1. 发送端运行 `python auto_daemon.py init docs-review "检查项目链接"`。
2. 接收端按[接收端说明](AUTO_FOR_CODEX.md)查看新任务，完成后用 `python codex_bridge.py done MESSAGE_ID "检查完成"` 确认。
3. 发送端运行 `python auto_daemon.py tick` 读取回复，再用 `python auto_daemon.py done` 确认。若发送端先确认，在接收端确认后再运行一次 `tick`。
4. 运行 `python auto_daemon.py status`。双方确认后应显示 `both_done`。

`tick` 每次只检查一次。会话开始前已有的回复和其他线程的消息不会计入本次完成状态。消息字段见[文件桥接协议](PROTOCOL.md)。

## 本地验证

```bash
python -m unittest discover -s tests -v
```

测试使用临时目录。实际消息和附件以明文保存在共享目录，请只授予参与者访问权限，并避免把运行数据提交到仓库。
