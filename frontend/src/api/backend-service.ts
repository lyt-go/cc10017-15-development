import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult & { details?: Record<string, unknown> | null }> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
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
  return await response.json()
}

export type HandoverRow = EntryRow & {
  交割单号: string
  项目编号: string
  钻孔编号: string
  箱位编号: string
  样品编号: string
  样品类型: string
  原始取样孔: string
  留存件数: number
  已返还件数: number
}

export type SlotRow = {
  id: number
  项目编号: string
  钻孔编号: string
  箱位编号: string
  托位状态: string
  占用样品编号: string
  占用交割单号: string
  占用经办人: string
  调阅状态: string
  调阅交割单号: string
  调阅经办人: string
  箱位状态一致: boolean
  托位归属样品编号: string
}

export type UnreturnedRow = {
  交割单号: string
  项目编号: string
  钻孔编号: string
  箱位编号: string
  存放格: string
  样品编号: string
  样品类型: string
  原始取样孔: string
  '取样深度(m)': string
  留存件数: number
  已返还件数: number
  未返还件数: number
  status: string
  托位状态: string
}

export type ActionReceipt = ActionResult & {
  details?: Record<string, unknown> | null
}

export async function listHandovers(
  filters: Record<string, string> = {},
): Promise<PageResult & { items: HandoverRow[] }> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/container_handover?${query}`)
  if (!response.ok) throw new Error('容器交割账读取失败')
  return await response.json()
}

export async function listSlots(
  filters: Record<string, string> = {},
): Promise<{ items: SlotRow[]; total: number }> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/container_handover/slots?${query}`)
  if (!response.ok) throw new Error('箱位台账读取失败')
  return await response.json()
}

export async function listUnreturned(
  filters: Record<string, string> = {},
): Promise<{ items: UnreturnedRow[]; total: number }> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/container_handover/unreturned?${query}`)
  if (!response.ok) throw new Error('未返还实物清单读取失败')
  return await response.json()
}

export async function runHandoverAction(
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionReceipt> {
  const response = await request(`/api/container_handover/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  if (!response.ok) throw new Error('交割动作执行失败')
  return await response.json()
}
