/**
 * 模块级可见性开关（只控制界面入口，不删数据、不改接口）。
 *
 * 舆情数据中台按需求默认隐藏：侧边栏入口、设置页的「全量删除舆情数据」、
 * 数据中台清理里的舆情分类都一起收起；/sentiment 直达也会显示「已隐藏」提示。
 *
 * 需要恢复时不用改代码：构建时把环境变量 `NEXT_PUBLIC_SHOW_SENTIMENT` 设为 `1`
 * （Docker 里加到 compose 的 build args / env，再重建 frontend 镜像）。
 */
export const MODULE_VISIBILITY = {
  /** 舆情数据中台（默认开启；如需隐藏可在构建时设置 NEXT_PUBLIC_SHOW_SENTIMENT=0） */
  sentiment: process.env.NEXT_PUBLIC_SHOW_SENTIMENT !== "0",
} as const

export type ModuleKey = keyof typeof MODULE_VISIBILITY

export function isModuleVisible(key: ModuleKey): boolean {
  return MODULE_VISIBILITY[key]
}
