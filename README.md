# FileGo

Windows 桌面定时文件复制工具。按组管理任务，将源文件或文件夹复制到对应目标，固定使用深色界面。

## 功能

- **一一配对**：源 #1 → 目标 #1，源 #2 → 目标 #2，每个任务可添加多组路径。
- **混合复制**：每条源路径独立选择单文件复制或文件夹整体备份；支持 `*`、`?` 通配符。
- **合并备份**：文件夹备份会复制新增文件、更新同名文件，不删除目标中额外的文件。
- **三种计划**：按分钟间隔、每日定时，或仅手动执行。
- **后台运行**：系统托盘、开机自启、单实例运行；任务和设置自动保存。

## 预览

当前深色界面，使用示例数据截取（2026-12-05）。

### 主窗口

![FileGo 深色主窗口](screenshots/main-window-dark.png)

### 任务编辑

![FileGo 深色任务编辑窗口](screenshots/task-dialog-dark.png)

## 运行

需要 Windows、Python 3.12。首次运行先安装依赖：

```powershell
git clone https://github.com/SakuraLoveForever/FileGo.git
cd FileGo
py -3.12 -m pip install -r requirements.txt
py -3.12 main.py
```

最小化到托盘启动：

```powershell
py -3.12 main.py --hidden
```

## 使用

1. 点击「新建组」，按用途组织备份任务。
2. 点击「添加任务」，填写名称及各组源、目标路径；相同序号一一对应。
3. 为每条源路径选择复制类型，再选择间隔、每日或手动计划，保存任务。
4. 点击任务的「运行」立即执行，或保持程序运行，等待计划触发。
5. 在「设置」中调整托盘、开机自启、通知和调度器轮询间隔。

定时任务需要 FileGo 持续运行。文件夹整体备份是合并更新，不是历史版本备份。

## 数据

数据保存在 `%USERPROFILE%\.filego\`：

- `tasks.json`：任务组与任务。
- `config.json`：应用设置。
- `filego.log`：运行日志。

## 许可证

MIT License
