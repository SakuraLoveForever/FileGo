# FileGo 设计系统

## 范围

Windows 桌面文件复制工具。沿用现有 ttkbootstrap 组件与布局，仅固定为深色，不重设计界面，不增加依赖。按 UI UX Pro Max 的既有设计系统复用原则执行。

## 视觉与组件

- 唯一主题：ttkbootstrap `darkly`，通过应用根窗口统一应用；旧配置中的 `theme` 不参与主题选择。
- 语义颜色：沿用 `darkly` 的 primary、success、info、danger、secondary；原生 Canvas 使用当前主题的 `colors.bg`，日志保留现有深色底与浅色文本。
- 文本对比度：primary 标签与描边按钮文字使用 `#8ab4e8`，secondary 标签、描边/链接按钮文字使用 `#adb5bd`，在 `#222222` 深色底上达到至少 4.5:1；填充按钮及悬停/按下状态保留主题配色。
- 字体层级：沿用系统默认字体、现有标题/正文大小；日志沿用 Consolas。
- 布局、间距、圆角、按钮样式：沿用现有主窗口、任务卡片与编辑对话框，不增加主题切换控件。
- 设置、任务编辑、任务组编辑共用应用主题；保留现有焦点、悬停、禁用状态与键盘交互，不添加装饰动效。

## 验证

以实际 Tk 控件检查首次启动、旧浅色配置、任务列表 Canvas、应用内对话框背景及文字对比度；验证设置保存仍保留其他行为选项。README 采用当前源码真实渲染的深色截图，仅展示示例路径。

## 参考

- [UI UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill)
- [ttkbootstrap 1.x 教程](https://ttkbootstrap.readthedocs.io/en/version-1/gettingstarted/tutorial/)
