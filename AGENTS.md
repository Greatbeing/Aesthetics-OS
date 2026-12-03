# AGENTS.md — 本仓库的 agent 协作约定

## 提交前硬性门槛（全绿才许提交）

1. python scripts/lint_skill.py .
2. python scripts/verify_utf8.py .
3. python scripts/test_aos.py（需 Pillow）
4. python scripts/test_euler_lens.py（需 numpy + Pillow）
5. python scripts/test_dsh_bridge.py（仅标准库）
6. python scripts/test_surface_contract.py（纯标准库，三方工具清单一致性）
7. python scripts/test_appreciate.py（需 Pillow，审美解读与防编造）

装有 mcp SDK 时另跑 scripts/test_mcp_server.py。测试失败先对照 test_aos.py 里的门检查 fixture（证据 ≥2、两种宽度、measured ≥1、最新成品有 pass 审判、理由 ≥20 字），失败是正常拒绝，不是 bug。

## 文本规范

- 所有 .md 用 LF；中文引号用「」『』“”；代码围栏外禁止直引号（lint_skill 实查并拒绝）。
- SKILL.md 与 KERNEL.md 的「13 项形式指纹」专指 measure.py 的 13 项指标；dHash 是附加像素签名，不计入，勿改该表述。

## 断言计数同步

README.md 结构树的断言数与 lib/index.js 头注释（形如 39+18+25）必须与各 test_*.py 的实际 check() 数量一致；改动任一测试套件后同步这两处。新增的 test_surface_contract.py 负责横向校验三面工具清单（桥 dispatch / lib/index.js 声明 / MCP 注册）是否漂移，计数仍靠人工同步——三处数字分散在不同文件里，自动核对需要额外解析脚本，收益小于手工同步的成本，故未做全自动。

## 设计事实（勿凭直觉改）

- measure.looks_like_repaint 是双信号与逻辑：判「确有变化」需形式指标越 3% 容差且 dHash 汉明距离 >4 同时成立；只有指标动（色彩/角落微调）仍判换皮。改 DHASH_SAME_BITS 前先实测：calm 与 shift=-0.22 的 calm2 汉明距离恰为 4（压线），真实位移断言必须用 shift=-0.30 的 fixture（汉明 6）。
- critique register 需匹配 prepare 签发的挑战令牌（防编造审判）；旧登记记录不含令牌，critique_gate 仍认可。
- 状态机兼容 Python 3.9 标准库（CI 3.9 矩阵守着）；禁止引入 3.10+ 运行时语法。

## 运维备注（DSH 沙箱）

- 跑 Python 测试先把 TMP/TEMP 指向非工作区目录，否则子进程二级建目录被拒。
- npm pack 前删除 scripts/__pycache__（files 白名单下 .npmignore 排除不生效）。
- 提交信息用 feat/fix/docs/chore 前缀 + 中文一句话；破坏性操作先确认。
