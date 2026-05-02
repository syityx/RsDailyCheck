# RsDailyCheck

Discuz 论坛每日签到脚本。

## 环境要求

- Python 3.9+
- Windows 任务计划程序（用于本地定时）

安装依赖：

```bash
pip install -r requirements.txt
```

## 配置

复制 [config-copy.ini](config-copy.ini) -> [config.ini](config.ini)，至少设置：

- `RS_USERNAME`
- `RS_PASSWORD`
- 可选：签到内容、日志、cookie 文件路径

## 运行

```bash
python main.py
```

## Cookie 说明

- 程序会优先尝试使用 `cookie.txt` 登录。
- 如果 cookie 不存在或已过期，会自动使用账号密码登录。
- 只要密码登录成功，会自动把最新 cookie 保存到 `cookie.txt`。

## 定时任务（Windows 任务计划程序）

创建一个每天 08:00 触发的任务。

1. 打开“任务计划程序”。
2. 选择“创建任务”（不要用“创建基本任务”）。
3. 触发器：
   - 新建触发器
   - 每日
   - 开始时间：08:00
4. 操作：
   - 新建操作：启动程序
   - 程序或脚本：`python`
   - 添加参数：`main.py`
   - 起始于：`E:\CodePython\RsDailyCheck`
5. 保存任务。

提示：如果使用虚拟环境，请将“程序或脚本”改为虚拟环境的 Python 路径。

## 日志

如果设置了 `RS_LOG_FILE`，日志文件达到 `RS_LOG_MAX_BYTES` 后会自动轮转。
