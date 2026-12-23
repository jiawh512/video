# 201 生成参数决策

stage3_video/render.py 读取以下环境变量。复验时记录模型、工作流、参考图顺序、提示词、种子、帧数与耗时。以下是未来实验准入条件，本次不运行生成。

* FILM_REF_SIZE 默认 match。放大到 max 的既有试验未改善身份，还多画红疤。只有同一角色在清晰基准卡、正确绑定下仍反复丢五官细节，才配对比较 max。检查疤痕、五官和耗时。
* FILM_USE_GUIDE 默认关闭。旧首帧可能把姿态和构图锁在动作开始之前，与 motion_beats 冲突。只有定场和文字约束仍不能稳定构图，且人工核对首帧与第一段动作一致时才设 1。首帧 index=0，复核起动、遮挡和末段动作。
* FILM_LIGHTNING 默认 1。外层默认 4 步，inner 6 步，显式 steps 优先。参见 stage4_finish/P1_artifacts.md 的配对样本。关闭加速并增加步数成本高，小样本不足以证明能稳定消除文字。FILM_AUTO_RETRY 默认 1，空间伪影触发换种评分，推镜和动作量另审。调用失败时缩帧保留参考图。
* 同类伪影跨种子持续出现且重试成本接近慢方案时，重开 Lightning 4 步与关闭加速 20 步的配对实验。每组只改目标变量，覆盖单人、双人和道具动作，盲审身份、动作完整度、伪影及每合格镜总耗时。跨镜重复改善且无明显倒退再改默认。

连续性初版采用深蓝书封、厚 2 cm、黑手机和灰金属安检台作为待验收设定。S31 合书，S32 按看书页推定镜间重新打开。S35 每人一台。visible_in 为现表镜号索引，修改 prop_refs 后同步更新并运行 selfcheck。白鞋只在 S9 全身镜注入。未确认的鞋款留空。

## P12 发布流程

* python -m film preflight 201 all 以实测旁白秒数优先，回退 duration_sec。超过 8 秒且至少两名角色、非旁白连续同人合并后至少三轮，或超过 6 秒且有效节拍不足两个，提示建议拆镜。节拍须有 action_en、非负起点、正时长且在镜内开始，重复时间段只计一次。超过 8 秒三等分全景→中景/过肩→近景，否则两等分中景/过肩→近景。实际剪点避开词中，不自动改表。
* expected_zoom 按推 push_in [0.95,1.35]、拉 pull_out [0.74,1.05]、固定 none [0.92,1.08]、其他 any 不限。缺字段沿用 [0.90,1.15]。中心相关按 0.05 步长搜 0.65–1.45，推裁首帧，拉裁末帧。边界命中可能饱和。201 S4 推 1.35 符合，S8 旧估算 1.25 新估算 1.45，需复核。
* python -m film qc 201 all 后运行 python -m film identity 201 --save，再运行 python -m film gate 201。局部 qc 不覆盖全章。archive 生成诊断档案后返回 gate 退出码。缺测或过期、背景 SKIP、选中原片仍失败、成片伪影、人数 WOULD_FAIL、黑屏、冻结、音画差均不可豁免。早期原片无人数项显示历史未测，必须有本轮分段人数检测。
* 在 CHAPTER_OUT 下豁免记录.md 按表头逐项填写，保留镜号、seed、版本及项目，填写实际理由、ISO 日期、决定人，决定改为人工豁免。原片人数和分段人数分列。待复核、未署名或版本不符无效。新告警按 gate 清单和 qc_latest.json 的 stamp 增行。详见 QC_VALIDATION.md。

## P16 入口

* 只配音用 python -m film narrate 204。已有 MP3 默认跳过，改词用 --shots 1,2 --force。
* run 全章依次执行 check、preflight、配音、渲染、全章 QC、identity --save、gate、archive.build。门禁未过仍保存诊断档案，退出非零。局部 run 和 --no-qc 不出发布结论。--check-only 在预检后停止。
* FILM_PERSON_QC 默认 shadow，显式设为 enforce 才让 WOULD_FAIL 参与换种。P15 使用 enforce。gate 对人数的判定独立于该开关。
