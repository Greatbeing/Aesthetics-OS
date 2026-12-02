# 更新日志

## 0.1.2（2026-12-02）

- **feat（critique）**：register 强制匹配 prepare 签发的挑战令牌——审判必须绑定同一成品的新鲜 prepare 记录，编造或复制旧审判 JSON 直接拒绝；旧登记记录不受影响。
- **feat（aos）**：状态文件损坏时给出明确诊断而非堆栈；evidence 重复登记同哈希成品时打印警示（不阻断）。
- **docs**：新增 AGENTS.md（agent 协作约定：提交门槛/文本规范/计数同步/设计事实/沙箱运维）；KERNEL 接口补 measure 行。
- **ci**：GitHub Actions 三版本矩阵（3.9/3.12/3.14）守住「3.9 标准库」承诺；README 加徽章（由并行代理改）。
- **chore**：版本 0.1.1 → 0.1.2。

## 0.1.1（2026-12-02）

- **fix（Windows）**：全部 CLI 与测试脚本强制 UTF-8 stdout/stderr——修复中文 Windows 默认 GBK 代码页下 ✅/⛔ 输出抛 UnicodeEncodeError 导致脚本中断（与 dsh_bridge.py 同一防护）。
- **feat（measure）**：新增 64 位 dHash 像素签名，换皮检测改为双信号与逻辑——判「确有变化」需形式指标越容差与 dHash 布局变化（汉明距离 >4）同时成立：只有指标动（色彩/局部微调，动不了 9×8 亮度布局）仍判「疑似只换皮」，堵住「改动一个角落伪装新方向」的绕过路径；只有布局动而指标几乎未动同样判变。旧 state.json 记录缺 dhash 时退回纯指标判断，向后兼容。
- **feat（aos）**：`aos.py measure` 新增 `--json`，输出机器可读指纹（含 dhash），便于桥接层与脚本解析。
- **docs**：README 中英「诚实边界」补「门禁防忽视，不防欺骗」；结构树补 dsh_bridge.py 与 test_dsh_bridge.py。
- **chore**：lint_skill 的非参考模块清单加入 CHANGELOG.md；版本号 0.1.0 → 0.1.1。
