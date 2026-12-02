# 更新日志

## 0.1.1（2026-12-02）

- **fix（Windows）**：全部 CLI 与测试脚本强制 UTF-8 stdout/stderr——修复中文 Windows 默认 GBK 代码页下 ✅/⛔ 输出抛 UnicodeEncodeError 导致脚本中断（与 dsh_bridge.py 同一防护）。
- **feat（measure）**：新增 64 位 dHash 像素签名，换皮检测改为双信号与逻辑——判「确有变化」需形式指标越容差与 dHash 布局变化（汉明距离 >4）同时成立：只有指标动（色彩/局部微调，动不了 9×8 亮度布局）仍判「疑似只换皮」，堵住「改动一个角落伪装新方向」的绕过路径；只有布局动而指标几乎未动同样判变。旧 state.json 记录缺 dhash 时退回纯指标判断，向后兼容。
- **feat（aos）**：`aos.py measure` 新增 `--json`，输出机器可读指纹（含 dhash），便于桥接层与脚本解析。
- **docs**：README 中英「诚实边界」补「门禁防忽视，不防欺骗」；结构树补 dsh_bridge.py 与 test_dsh_bridge.py。
- **chore**：lint_skill 的非参考模块清单加入 CHANGELOG.md；版本号 0.1.0 → 0.1.1。
