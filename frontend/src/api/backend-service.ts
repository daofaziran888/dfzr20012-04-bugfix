import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

async function readJson<T>(response: Response, fallback: string): Promise<T> {
  try {
    return (await response.json()) as T
  } catch {
    throw new Error(fallback)
  }
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(
    Object.entries(filters).filter(([, value]) => value.trim()),
  )
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result = await readJson<PageResult>(response, '业务数据解析失败')
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function getEntry(key: string, id: number): Promise<EntryRow> {
  const response = await request(`/api/${key}/${id}`)
  if (!response.ok) throw new Error('业务记录读取失败')
  return await readJson<EntryRow>(response, '业务记录解析失败')
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await readJson<ActionResult>(
    response,
    response.ok ? '登记结果解析失败' : '登记失败',
  )
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await readJson<ActionResult>(
    response,
    response.ok ? '操作结果解析失败' : '操作失败',
  )
}

/** 附件补交后恢复原扫描：沿用原报告，只追加新核实且此前不存在的风险。 */
export async function retryScan(
  key: string,
  id: number,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/retry-scan`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await readJson<ActionResult>(
    response,
    response.ok ? '重试结果解析失败' : '重试扫描失败',
  )
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(
    Object.entries(filters).filter(([, value]) => value.trim()),
  ).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await readJson<OverviewResult>(response, '运营概览解析失败')
}
