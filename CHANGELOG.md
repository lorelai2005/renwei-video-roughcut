# CHANGELOG

## 0.2.1 - 2026-12-08

### Security

- 首次公开前的整体脱敏：文档中的城市/活动名替换为占位符
- 重写 Git 历史，旧版本不再包含脱敏前内容

## 0.2.0 - 2026-12-08

### Added

- `skills/local-video-rough-cut-jianying`：本地视频粗剪 skill（版本 `2026.12.03`）
  - `SKILL.md`：五种模式的判断表、工作流程、工作边界
  - `references/`：字幕呈现规范 v3、混剪流程、环境路径表、人流模式细节、一镜到底自剪
  - `scripts/`：探针、索引、转写、切点、建草稿（A/B/B′/C/D）、质检
  - `setup/`：换机自检 `check_env.py` + 四个 smoke
  - `tools/`：字幕变体校验
- `docs/模式说明.md`：五种模式对照、判断信号、两道闸门、输出约定
- `docs/安装与验收.md`：换机安装、工具链、自检与 smoke 期望输出

### Changed

- README 重写：职责与边界、功能与用法（对应《仁维业务ai操作手册》）、目录结构、快速开始、运行环境、环境变量

### 有意排除

| 内容 | 原因 |
| --- | --- |
| `__pycache__/`、`*.pyc` | 编译缓存 |
| `setup/detected.json` | 旧机器的探测结果，含旧路径；新机器重新生成 |
| `references/subtitle-spec-v3-source/extract/`（约 1.9 MB） | 从剪映草稿抽出的 1,157 条字幕派生数据，可由 `extract_segments.py` 重生成；规范正文与样式明细表已入仓 |

## 0.1.0 - 2026-12-08

### Added

- 仓库初始化：README（职责与边界）、协作规范、版本文件、忽略规则
