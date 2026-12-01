/** 工作台的记录、分页结果与操作回执。 */

export type CellValue = string | number | boolean | null | undefined

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: CellValue
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 登记表单展示的字段；缺省为全部字段 */
  createFields?: string[]
  /** 需要多行显示的字段 */
  multilineFields?: string[]
  /** 登记表单中的多行文本字段 */
  textareaFields?: string[]
  /** 支持「恢复原扫描」的模块 */
  rescanAction?: string
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
