/** 采样包交接工作流接口封装。 */
import { request } from './client'

export type AnyRecord = Record<string, any>

export interface PackageSummary {
  id: number
  包号: string
  package_no: string
  名称: string
  调查区域: string
  目标物种: string
  status: string
  回交状态: string
  样带数: number
  观察点总数: number
  凭据总数: number
  确认次数: number
  累计确认数量: number
  [key: string]: unknown
}

export interface PackageListResult {
  items: PackageSummary[]
  total: number
}

export interface PackageDetailResult {
  ok: boolean
  message?: string
  package: AnyRecord
}

export interface WorkflowResult {
  ok: boolean
  message: string
  [key: string]: any
}

async function readJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    throw new Error(`接口返回 ${response.status}，采样包操作未完成`)
  }
  return (await response.json()) as T
}

export function listSamplingPackages(): Promise<PackageListResult> {
  return readJson<PackageListResult>('/api/sampling-packages')
}

export function getSamplingPackage(ref: string | number): Promise<PackageDetailResult> {
  return readJson<PackageDetailResult>(`/api/sampling-packages/${encodeURIComponent(String(ref))}`)
}

export function postSamplingAction(
  ref: string | number,
  action: string,
  body: Record<string, unknown> = {},
): Promise<WorkflowResult> {
  return readJson<WorkflowResult>(`/api/sampling-packages/${encodeURIComponent(String(ref))}/${action}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function downloadSamplingPackage(ref: string | number, format: 'json' | 'csv' = 'json'): Promise<void> {
  const response = await request(
    `/api/sampling-packages/${encodeURIComponent(String(ref))}/export?format=${format}`,
  )
  if (!response.ok) throw new Error('采样包导出失败')
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `sampling-package-${ref}.${format === 'csv' ? 'csv' : 'json'}`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}
