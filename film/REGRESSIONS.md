# P0–P9 视觉回归表

在工作区执行 python -m film selfcheck。标「静」的项目检查代码或当前 201 数据，其余需回放或人工对照。路径相对 film，编译器指 stage2_prompts/compile.py，渲染器指 stage3_video/render.py。

现象 | 原因 | 处理 | 位置 | 回归用例
---|---|---|---|---
旁白漏句 | 拆镜截断 | 拼回原文核对 | stage2_prompts/storyboard.py | check 201
镜号错位 | 开场一拆三 | 按现表编号 | continuity_bible.json | 静 S1–38
首帧抢动作 | 自动拾取旧图 | 显式开关 | 渲染器 | 静 默认关
首帧偏移 | 从一计数 | 从零开始 | 渲染器 | 静 index 0
身份漂移或多疤 | 放大参考 | 默认 match | 渲染器 | 静 参数
中文混入 | 动作回退 | 拦截非英文 | 编译器 validate | 静 全镜
长提示漏检 | 两端阈值不同 | 共用 validate | stage4_finish/preflight.py、渲染器 | 静 边界
参考为空 | 键名不同 | 同步双别名 | 编译器 | 静 refs
角色消失 | 缺基准图 | 逐人核对路径 | stage2_prompts/assets.py | 静 双人镜
图号悬空 | 删除定场图 | 核对编号和绑定 | 编译器 | 静 Picture
重试换脸 | 缩减参考 | 仅缩帧 | 渲染器 | 静 三次 refs
画面僵住 | 构图覆盖动作 | 保留分段动作 | 编译器 | 静 S1–3
贴纸文字 | 随机伪影 | 评分换种 | stage4_finish/artifacts.py | P1_artifacts.md 样本
误重试 | 推镜也有运动 | 运动单独复核 | 渲染器 choose_seed | 回放推镜
多人入画 | 背景人误算 | 对照人数与豁免 | stage4_finish/people.py | S9 与 S6
背景漂移 | 家具未锁 | 按景绑定 | stage4_finish/background.py、编译器 | 比对 S1、4
桌子变色 | 缺外观 | 锁浅木薄金属腿 | continuity.py | 静 蓝桌冲突
特写多物 | 全景锚点泄漏 | 按可见性过滤 | continuity.py | 静 S6
手机换手 | 动作未指侧 | 锁右手右耳 | continuity.py | 静 左耳冲突
书变色 | 逐镜独立描述 | 共用书 ID | continuity_bible.json | 对比 S20、31
胸牌复现 | 卡片带字 | 标记复核 | asset_check.py | asset-check 三张新卡
无法复盘 | 选种与工作流分离 | 镜号和 seed 联查 | common/records.py、渲染器 | 静 38 份记录
阈值虚高可信度 | 校准集重复 | 按版本隔离并列分母 | QC_VALIDATION.md | _diag 排除、P9 修前后
漏检静默放行 | 缺记录或未签署 | gate 非零并逐项列单 | stage4_finish/gate.py | 202 S18、32 和背景 SKIP
长镜僵住 | 多轮或节拍不足 | preflight 建议拆镜 | stage4_finish/preflight.py | 201 S4、6/8 秒边界
设计推镜误警 | 越界裁图和统一阈值 | 分向裁剪并按 expected_zoom 验收 | stage4_finish/qc_auto.py | 201 S4
发顶裁切 | 脸框不含头发 | 3% 警告及 10% 复核 | stage4_finish/people.py、qc_auto.py | 201 S3、202 S11

## P20｜有动作留白的镜头按成片音轨检验

301 的 5 秒镜头含动作和反应时间，干声 MP3 通常短于该时长。旧 QC 把 MP4 容器时长和干声长度相减，导致 P18 的 38 镜误报。配音输出作为干声保留，终混按镜头帧数换算 48 kHz 样本数，按对白入点放置干声，再补静音到镜头尾。拼接时按时间线拼接 PCM，并将整条 PCM 编为一条 AAC 音轨。

QC 的音画差改用合成片段内视频、音频流的起点、终点和时长，沿用 0.06 秒容差。任一流缺失或时间信息无效记硬失败。门禁继续读 QC 标记并校验输入时间戳。这个检查覆盖流边界，表演和对白入点仍需人工复核。以 301 的 40 镜、4809 帧及三份输出的流边界做回归。
