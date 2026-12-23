# M7 · 用户引导与国际化

[正式规格](../../.scratch/m7-onboarding-i18n/spec.md) · [依赖关系](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M7-01

**切换并记住 Dashboard 语言**　前端 · 第 18 批 · [通过](../../docs/verification/M7-01.md)

**前置**　[M6-09](M6-release.md#m6-09)　｜　**直接后续**　[M7-02](M7-onboarding-i18n.md#m7-02)

[实施工单](../../.scratch/m7-onboarding-i18n/issues/01-language-switch.md) · [R59](../decision-record.md#r59)

- [x] 交付 用户可在当前页面切换语言并在刷新后恢复选择。
- [x] 验收 无偏好时始终英文，切换不丢失输入和任务。
- [x] 留存可复现的命令、环境、结果与已知限制。

## M7-02

**完成七页与公共组件的三语适配**　前端 · 第 19 批 · [通过](../../docs/verification/M7-02.md)

**前置**　[M7-01](M7-onboarding-i18n.md#m7-01)　｜　**直接后续**　[M7-03](M7-onboarding-i18n.md#m7-03)

[实施工单](../../.scratch/m7-onboarding-i18n/issues/02-dashboard-pages.md) · [R59](../decision-record.md#r59)

- [x] 交付 每种语言均可独立完成管理和检索操作。
- [x] 验收 三语页面可用，切换后已显示的反馈同步更新。
- [x] 留存可复现的命令、环境、结果与已知限制。

## M7-03

**本地化诊断与数值并检查翻译完整性**　前端 · 第 20 批 · [通过](../../docs/verification/M7-03.md)

**前置**　[M7-02](M7-onboarding-i18n.md#m7-02)　｜　**直接后续**　[M7-05](M7-onboarding-i18n.md#m7-05)

[实施工单](../../.scratch/m7-onboarding-i18n/issues/03-messages-formats.md) · [R59](../decision-record.md#r59)、[R60](../decision-record.md#r60)

- [x] 交付 三语资源可校验，原始诊断与证据可核对。
- [x] 验收 缺键或参数不一致可检出，已知提示可读，原始数据不变。
- [x] 留存可复现的命令、环境、结果与已知限制。

## M7-04

**编写三语 README 与可复现示例**　文档 · 第 18 批 · [通过](../../docs/verification/M7-04.md)

**前置**　[M6-09](M6-release.md#m6-09)　｜　**直接后续**　[M7-05](M7-onboarding-i18n.md#m7-05)

[实施工单](../../.scratch/m7-onboarding-i18n/issues/04-readme-guides.md) · [R58](../decision-record.md#r58)

- [x] 交付 三个入口均可独立完成一次真实检索与回读。
- [x] 验收 逐语言复现示例并重启复查个人库。
- [x] 留存可复现的命令、环境、结果与已知限制。

## M7-05

**补齐实机截图并整理开发者入口**　文档 · 第 21 批 · [通过](../../docs/verification/M7-05.md)

**前置**　[M7-03](M7-onboarding-i18n.md#m7-03)、[M7-04](M7-onboarding-i18n.md#m7-04)　｜　**直接后续**　[M7-06](M7-onboarding-i18n.md#m7-06)

[实施工单](../../.scratch/m7-onboarding-i18n/issues/05-screenshots-navigation.md) · [R58](../decision-record.md#r58)、[R60](../decision-record.md#r60)

- [x] 交付 读者能对照实机界面查证，维护者能找到原开发资料。
- [x] 验收 三语图片与界面一致，开发入口及原有引用可达。
- [x] 留存可复现的命令、环境、结果与已知限制。

## M7-06

**联验三语引导和离线安装包**　验收 · 第 22 批 · [通过](../../docs/verification/M7-06.md)

**前置**　[M7-05](M7-onboarding-i18n.md#m7-05)　｜　**直接后续**　无

[实施工单](../../.scratch/m7-onboarding-i18n/issues/06-offline-acceptance.md) · [R58](../decision-record.md#r58)、[R59](../decision-record.md#r59)、[R60](../decision-record.md#r60)

- [x] 交付 形成可复核的三语端到端与离线安装记录。
- [x] 验收 断网可访问七页并切换语言，重启后个人库可回读。
- [x] 留存可复现的命令、环境、结果与已知限制。
