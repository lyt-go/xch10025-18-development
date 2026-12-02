<template>
  <section class="sampling-page" data-testid="sampling-view">
    <header class="sp-head">
      <div>
        <h2>采样包交接 · 回填详情</h2>
        <p class="sp-desc">
          栖息地调查导出可回填采样包，外业用现场时间核对采样资格、交回普查采样凭据；
          普查负责人可分段采用边界内点位，或待同一条样带边界复核齐备后整条采用。
        </p>
      </div>
      <div class="sp-head-actions">
        <label class="actor-pick">
          操作角色
          <select v-model="actor" class="role-select" data-testid="actor-select">
            <option value="普查负责人">普查负责人</option>
            <option value="普查员">普查员</option>
            <option value="复核员">复核员（栖息地）</option>
            <option value="甲">甲（外业调查员）</option>
          </select>
        </label>
        <button class="btn" data-testid="btn-refresh" type="button" @click="refresh">刷新详情</button>
        <button class="btn" data-testid="btn-export-json" type="button" @click="onDownload('json')">导出采样包 JSON</button>
        <button class="btn" data-testid="btn-export-csv" type="button" @click="onDownload('csv')">导出凭据清单 CSV</button>
      </div>
    </header>

    <div v-if="pageError" class="banner banner-error" data-testid="page-error">{{ pageError }}</div>
    <div v-if="banner" class="banner" :class="banner.ok ? 'banner-ok' : 'banner-error'" data-testid="action-banner">
      <span>{{ banner.text }}</span>
      <button type="button" class="banner-close" aria-label="关闭提示" @click="banner = null">×</button>
    </div>

    <div v-if="loading && !pkg" class="loading-box">采样包加载中…</div>

    <template v-else>
      <!-- 采样包概要 -->
      <div class="pkg-card" data-testid="package-card">
        <div class="pkg-title-row">
          <h3 data-testid="package-no">包号：{{ P.包号 ?? currentRef }}</h3>
          <span class="badge" :class="statusClass(P.status)" data-testid="package-status">{{ P.status }}</span>
          <span class="badge badge-muted">回交状态：{{ P.回交状态 }}</span>
        </div>
        <dl class="pkg-meta">
          <div><dt>名称</dt><dd>{{ P.名称 }}</dd></div>
          <div><dt>调查区域</dt><dd>{{ P.调查区域 }}</dd></div>
          <div><dt>目标物种 / 方法</dt><dd>{{ P.目标物种 }} · {{ P.调查方法 }}</dd></div>
          <div><dt>调查周期</dt><dd>{{ P.调查周期 }}</dd></div>
          <div><dt>导出信息</dt><dd>{{ P.导出时间 }} · {{ P.导出人 }}</dd></div>
          <div><dt>样带构成</dt><dd>A、B 两条样带（同一包）</dd></div>
        </dl>
        <div class="pkg-actions">
          <button class="btn primary" data-testid="btn-handback" type="button" :disabled="busy === 'handback'" @click="doHandback">
            {{ P.handback ? '已回交（重复回交幂等）' : '回交普查（保留 A 原始观察与现场依据）' }}
          </button>
          <button class="btn" data-testid="btn-import" type="button" @click="openImport('A')">回填导入观察</button>
        </div>
      </div>

      <!-- 边界更正 + 复查限制 -->
      <div class="notice-grid">
        <div class="notice notice-warn" data-testid="boundary-notice">
          <h4>周四边界更正{{ correction ? `（${correction.id} · ${correction.issued_at}）` : '' }}</h4>
          <p>{{ correction?.summary }}</p>
          <ul class="class-list">
            <li
              v-for="(state, code) in (correction?.classifications ?? {})"
              :key="String(code)"
              :class="state === '边界外' ? 'cls-out' : 'cls-in'"
            >
              <strong>{{ code }}</strong>：{{ state }}
            </li>
          </ul>
          <p class="muted">更正不撤销周三现场签收凭据，A 的原始观察继续保留。</p>
        </div>
        <div class="notice notice-danger" data-testid="restriction-notice">
          <h4>复查限制{{ restriction ? `（${restriction.id}）` : '' }}</h4>
          <p class="restriction-text">{{ restriction?.scope_text }}</p>
          <p>适用范围：{{ restriction?.applies_to }}</p>
          <p>
            当前状态：
            <strong :class="restriction?.status === '生效中' ? 'text-danger' : 'text-ok'" data-testid="restriction-status">
              {{ restriction?.status }}
            </strong>
          </p>
          <button class="btn primary" data-testid="btn-confirm-boundary" type="button" :disabled="busy === 'confirm'" @click="doConfirmBoundary">
            复核员确认南段新边界并发出补采
          </button>
        </div>
      </div>

      <!-- 交接时间线 -->
      <section class="card" data-testid="events-card">
        <h4>交接时间线</h4>
        <ol class="timeline">
          <li v-for="(ev, i) in (P.events ?? [])" :key="i" class="tl-item" :data-testid="`event-${i}`">
            <span class="tl-at">{{ ev.at }}</span>
            <span class="tl-type">{{ ev.type }}</span>
            <div class="tl-body">
              <strong>{{ ev.title }}</strong>
              <span class="tl-actor">{{ ev.actor }}</span>
              <p>{{ ev.detail }}</p>
            </div>
          </li>
        </ol>
      </section>

      <!-- 样带 A / B -->
      <section class="transect-grid">
        <article
          v-for="t in transects"
          :key="String(t.code)"
          class="transect-card"
          :data-testid="`transect-${t.code}`"
          :data-walked="String(t.walked)"
        >
          <header class="t-head">
            <h3>样带 {{ t.code }} <span class="t-name">{{ t.name }}</span></h3>
            <span class="badge" :class="t.sampled ? 'badge-ok' : 'badge-muted'" :data-testid="`transect-${t.code}-status`">
              {{ t.sampled ? `已采样 · ${t.sampled_by} · ${t.sampled_at}` : '尚未有人采' }}
            </span>
          </header>
          <p class="t-route">{{ t.route_version || t.route_desc }}</p>
          <div class="segment-row">
            <span v-for="seg in (t.segments ?? [])" :key="String(seg.code)" class="segment-chip" :class="segmentClass(seg)">
              {{ seg.name || seg.code }}：{{ seg.boundary_state }}
            </span>
          </div>

          <table class="data-table obs-table" :data-testid="`obs-table-${t.code}`">
            <thead>
              <tr>
                <th>观察点</th>
                <th>位置</th>
                <th>数量</th>
                <th>现场实际时间</th>
                <th>观测人</th>
                <th>现场签收凭据</th>
                <th>边界归属</th>
                <th>本期资格</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="o in (t.observations ?? [])"
                :key="String(o.observation_key || o.point_code)"
                :data-testid="`point-row-${o.point_code}`"
                :class="{ 'row-out': !o.in_current_boundary }"
              >
                <td>
                  <strong>{{ o.point_code }}</strong>
                  <div class="muted">{{ o.segment_code || o.分段 }}</div>
                </td>
                <td class="loc-cell">{{ o.location || o.位置 }}</td>
                <td class="num">{{ o.count }}</td>
                <td class="nowrap">{{ o.observed_at || o.现场实际时间 }}</td>
                <td>{{ o.observer || o.观测人 }}</td>
                <td class="cred-cell">
                  <template v-if="o.credential">
                    <div class="cred-no">{{ o.credential.credential_no || o.credential.签收编号 }}</div>
                    <div class="muted">
                      {{ o.credential.signer || o.credential.签收人 }} ·
                      {{ o.credential.signed_at || o.credential.签收时间 }}
                    </div>
                    <span class="badge" :class="credClass(o.credential)">
                      {{ o.credential.status || o.credential.凭据状态 }}{{ o.credential.revoked ? ' · 已撤销' : ' · 未撤销' }}
                    </span>
                  </template>
                  <span v-else class="text-danger">无现场凭据</span>
                </td>
                <td><span class="badge" :class="o.in_current_boundary ? 'badge-ok' : 'badge-danger'">{{ o.boundary_state || o.边界归属 }}</span></td>
                <td><span class="badge" :class="o.eligible ? 'badge-ok' : 'badge-muted'">{{ o.eligible ? '可计入本期' : '不计入本期' }}</span></td>
              </tr>
              <tr v-if="!(t.observations && t.observations.length)">
                <td colspan="8" class="empty-state" data-testid="b-empty">
                  {{ t.empty_note || '该样带尚无实地观察与签收凭据。' }}
                </td>
              </tr>
            </tbody>
          </table>

          <div v-if="t.code === 'A'" class="t-actions">
            <button class="btn primary" data-testid="btn-adopt-segmented" type="button" :disabled="busy === 'seg'" @click="doAdoptSegmented">
              普查负责人：分段采用边界内两处（4 + 6 = 10 只）
            </button>
            <button class="btn" data-testid="btn-adopt-whole" type="button" :disabled="busy === 'whole'" @click="doAdoptWhole">
              整条采用样带 A（需南段边界复核齐备）
            </button>
            <button class="btn" data-testid="btn-resample-open" type="button" @click="openResample">
              外业：从原包提交南段补采
            </button>
          </div>
          <div v-else class="t-actions t-actions-b">
            <button class="btn" data-testid="btn-import-b" type="button" @click="openImport('B')">为样带 B 回填真实观察</button>
            <span class="muted">B 确实还未走过，不得用 A 的记录填满其样带。</span>
          </div>

          <div v-if="t.adoption" class="adoption-line" data-testid="adoption-state">
            ✅ 已{{ t.adoption.mode }}：确认 {{ t.adoption.count }} 只（确认#{{ t.adoption.confirmation_id }}）
          </div>
          <div v-if="t.code === 'A' && t.boundary_review" class="review-line" data-testid="review-state">
            南段边界复核状态：<strong>{{ t.boundary_review.status }}</strong>
            <template v-if="t.boundary_review.resample_observation_key">
              · 补采观察 {{ t.boundary_review.resample_observation_key }}
            </template>
          </div>
        </article>
      </section>

      <!-- 普查本期确认 -->
      <section class="card" data-testid="confirmations-panel">
        <h4>普查实际提交的本期确认（{{ confirmations.length }}）</h4>
        <p v-if="!confirmations.length" class="empty-state" data-testid="no-confirmation">
          尚无普查确认。回交后，普查负责人可对边界内两处先做分段采用；选择整条核对的样带仍留在原包待回填。
        </p>
        <article v-for="c in confirmations" :key="String(c.id)" class="conf-card" :data-testid="`confirmation-${c.id}`">
          <header class="conf-head">
            <h5>{{ c.kind }} · 仅确认 {{ c.count }} 只 / {{ c.point_count }} 处位置</h5>
            <span class="badge badge-ok" data-testid="conf-status">{{ c.status }}</span>
            <span class="muted">
              {{ c.adopted_by }} · {{ c.adopted_at }} · 包号 {{ c.package_no }}
              · 普查记录 #{{ c.census_record_id ?? '—' }}
            </span>
          </header>
          <table class="data-table">
            <thead>
              <tr><th>观察点 / 分段</th><th>位置</th><th>数量</th><th>现场实际时间</th><th>观测人</th><th>签收凭据</th></tr>
            </thead>
            <tbody>
              <tr v-for="loc in (c.locations ?? [])" :key="String(loc.point_code)" :data-testid="`conf-loc-${c.id}-${loc.point_code}`">
                <td><strong>{{ loc.point_code }}</strong><div class="muted">{{ loc.segment }}</div></td>
                <td class="loc-cell">{{ loc.location }}</td>
                <td class="num"><strong>{{ loc.count }}</strong></td>
                <td class="nowrap" data-testid="conf-field-time">{{ loc.observed_at }}</td>
                <td>{{ loc.observer }}</td>
                <td class="cred-cell">{{ loc.credential_no }}<div class="muted">{{ loc.credential_status }}</div></td>
              </tr>
            </tbody>
          </table>
          <div v-if="c.excluded && c.excluded.length" class="excluded">
            <span class="excluded-label">未并入本期的原始观察（保留现场依据）：</span>
            <span
              v-for="x in c.excluded"
              :key="String(x.point_code)"
              class="ex-tag"
              :data-testid="`conf-excluded-${c.id}-${x.point_code}`"
            >
              {{ x.point_code }}（{{ x.count }} 只）：{{ x.reason }}
            </span>
          </div>
          <p class="muted idem-line">幂等键：{{ c.idempotency_key }}</p>
        </article>
      </section>

      <!-- 回填资格核验审计 -->
      <section v-if="(P.backfill_attempts ?? []).length" class="card" data-testid="audit-card">
        <h4>回填资格核验记录（{{ P.backfill_attempts.length }}）</h4>
        <ul class="audit-list">
          <li v-for="(a, i) in P.backfill_attempts" :key="i">
            <span class="muted">{{ a.at }}</span>
            {{ a.point_code ? `${a.point_code} · ` : '' }}<span class="text-danger">{{ a.reason }}</span>
          </li>
        </ul>
      </section>
    </template>

    <!-- 回填导入弹窗 -->
    <div v-if="showImport" class="modal-backdrop" data-testid="import-modal" @click.self="showImport = false">
      <form class="modal modal-wide" @submit.prevent="submitImport">
        <h3>回填现场观察与采样凭据</h3>
        <p class="muted">
          每条记录须填写现场实际时间，并附已确认、未撤销的现场签收凭据。
          周四之后补填为周三但无凭据的记录不会计为旧时段采样；A 的记录不能回填到 B。
        </p>
        <div class="form-grid">
          <label>样带
            <select v-model="importForm.transect" data-testid="import-transect">
              <option value="A">A</option>
              <option value="B">B</option>
            </select>
          </label>
          <label>观察点编号
            <input v-model="importForm.point_code" data-testid="import-point" placeholder="如 A-P4 / B-P1" required />
          </label>
          <label>数量（只）
            <input v-model.number="importForm.count" type="number" min="0" data-testid="import-count" required />
          </label>
          <label>现场实际时间
            <input v-model="importForm.observed_at" data-testid="import-time" placeholder="2026-06-05 09:30" required />
          </label>
          <label>观测人
            <input v-model="importForm.observer" data-testid="import-observer" placeholder="甲" required />
          </label>
          <label>时段 / 说明
            <input v-model="importForm.period" data-testid="import-period" placeholder="如 周三旧时段 / 周四后补采" />
          </label>
          <label class="span-2">位置
            <input v-model="importForm.location" data-testid="import-location" placeholder="观察点位置 / 坐标" />
          </label>
          <label>签收编号
            <input v-model="importForm.credential_no" data-testid="import-cred-no" placeholder="QS-..." />
          </label>
          <label>签收人
            <input v-model="importForm.signer" data-testid="import-signer" />
          </label>
          <label>签收时间
            <input v-model="importForm.signed_at" data-testid="import-sign-time" placeholder="2026-06-05 11:10" />
          </label>
          <label>凭据状态
            <input v-model="importForm.credential_status" data-testid="import-cred-status" placeholder="已确认" />
          </label>
        </div>
        <div v-if="importResult" class="banner" :class="importResult.ok ? 'banner-ok' : 'banner-error'" data-testid="import-result">
          <div>{{ importResult.message }}</div>
          <ul v-if="importResult.rejected && importResult.rejected.length" class="reject-list">
            <li v-for="(r, i) in importResult.rejected" :key="i">{{ r.point_code || `#${r.index}` }}：{{ r.reason }}</li>
          </ul>
        </div>
        <div class="page-actions modal-actions">
          <button type="button" class="btn" @click="showImport = false">关闭</button>
          <button type="submit" class="btn primary" data-testid="submit-import" :disabled="busy === 'import'">
            {{ busy === 'import' ? '提交中…' : '提交回填' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 南段补采弹窗 -->
    <div v-if="showResample" class="modal-backdrop" data-testid="resample-modal" @click.self="showResample = false">
      <form class="modal modal-wide" @submit.prevent="submitResample">
        <h3>提交 A 南段补采（从原包办理）</h3>
        <p class="muted">
          必须是周四边界更正之后的新实地观察：使用新观察点编号、新现场时间与新签收凭据；
          不得把第三处周三观察 A-P3（3 只）或其凭据 QS-A-20260603-03 冒充补采结果。
        </p>
        <div class="form-grid">
          <label>新观察点编号
            <input v-model="resampleForm.point_code" data-testid="resample-point" placeholder="A-S4" required />
          </label>
          <label>数量（只）
            <input v-model.number="resampleForm.count" type="number" min="0" data-testid="resample-count" required />
          </label>
          <label>现场实际时间
            <input v-model="resampleForm.observed_at" data-testid="resample-time" placeholder="2026-06-05 09:30" required />
          </label>
          <label>观测人
            <input v-model="resampleForm.observer" data-testid="resample-observer" />
          </label>
          <label class="span-2">位置
            <input v-model="resampleForm.location" data-testid="resample-location" placeholder="南段新边界下的定位点" />
          </label>
          <label>新签收编号
            <input v-model="resampleForm.credential_no" data-testid="resample-cred-no" placeholder="QS-A-RS-..." required />
          </label>
          <label>签收人
            <input v-model="resampleForm.signer" data-testid="resample-signer" />
          </label>
          <label>签收时间
            <input v-model="resampleForm.signed_at" data-testid="resample-sign-time" placeholder="2026-06-05 11:10" required />
          </label>
          <label>凭据状态
            <input v-model="resampleForm.credential_status" />
          </label>
        </div>
        <div v-if="resampleError" class="banner banner-error" data-testid="resample-error">{{ resampleError }}</div>
        <div class="page-actions modal-actions">
          <button type="button" class="btn" @click="showResample = false">取消</button>
          <button type="submit" class="btn primary" data-testid="submit-resample" :disabled="busy === 'resample'">
            {{ busy === 'resample' ? '提交中…' : '提交补采结果' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import {
  downloadSamplingPackage,
  getSamplingPackage,
  listSamplingPackages,
  postSamplingAction,
  type AnyRecord,
  type PackageSummary,
  type WorkflowResult,
} from '@/api/sampling'

const route = useRoute()

const packages = ref<PackageSummary[]>([])
const currentRef = ref<string>('1')
const pkg = ref<AnyRecord | null>(null)
const loading = ref(false)
const pageError = ref('')
const banner = ref<{ ok: boolean; text: string } | null>(null)
const actor = ref('普查负责人')
const busy = ref('')

const showImport = ref(false)
const showResample = ref(false)
const importResult = ref<WorkflowResult | null>(null)
const resampleError = ref('')

const importForm = reactive({
  transect: 'A',
  point_code: '',
  location: '',
  count: 4,
  observed_at: '',
  observer: '甲',
  period: '',
  credential_no: '',
  signer: '甲',
  signed_at: '',
  credential_status: '已确认',
})

const resampleForm = reactive({
  point_code: 'A-S4',
  location: '',
  count: 5,
  observed_at: '2026-06-05 09:30',
  observer: '甲',
  credential_no: 'QS-A-RS-20260605-01',
  signer: '甲',
  signed_at: '2026-06-05 11:10',
  credential_status: '已确认',
})

const P = computed<AnyRecord>(() => pkg.value ?? {})
const transects = computed<AnyRecord[]>(() => (pkg.value?.transects as AnyRecord[]) ?? [])
const confirmations = computed<AnyRecord[]>(() => (pkg.value?.confirmations as AnyRecord[]) ?? [])
const correction = computed<AnyRecord | null>(() => pkg.value?.boundary_corrections?.[0] ?? null)
const restriction = computed<AnyRecord | null>(
  () =>
    (pkg.value?.restrictions?.find((r: AnyRecord) => r.target_segment === '南段') as AnyRecord | undefined)
    ?? (pkg.value?.restrictions?.[0] as AnyRecord | undefined)
    ?? null,
)

function errMsg(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败'
}

function statusClass(status: unknown): string {
  const text = String(status ?? '')
  if (text.includes('采用') || text === '已回交') return 'badge-ok'
  if (text === '待回交' || text === '已导出') return 'badge-warn'
  return 'badge-muted'
}

function credClass(cred: AnyRecord | undefined): string {
  const status = String(cred?.status || cred?.凭据状态 || '')
  if (cred?.revoked || /撤销|作废|无效/.test(status)) return 'badge-danger'
  return 'badge-ok'
}

function segmentClass(seg: AnyRecord): string {
  const state = String(seg.boundary_state || '')
  if (state.includes('外')) return 'chip-out'
  if (state.includes('待') || state.includes('更正')) return 'chip-warn'
  return 'chip-in'
}

async function loadList(): Promise<void> {
  try {
    const result = await listSamplingPackages()
    packages.value = result.items
  } catch (error) {
    pageError.value = errMsg(error)
  }
}

async function loadDetail(ref?: string): Promise<void> {
  const target = ref ?? currentRef.value
  loading.value = true
  pageError.value = ''
  try {
    const result = await getSamplingPackage(target)
    pkg.value = result.package
    currentRef.value = String(result.package.id ?? target)
  } catch (error) {
    pageError.value = errMsg(error)
    pkg.value = null
  } finally {
    loading.value = false
  }
}

async function refresh(): Promise<void> {
  await loadList()
  await loadDetail()
}

function showBanner(result: WorkflowResult): void {
  banner.value = { ok: Boolean(result.ok), text: result.message || (result.ok ? '操作完成' : '操作被业务规则拒绝') }
}

async function runAction(key: string, action: string, body: Record<string, unknown>): Promise<WorkflowResult> {
  busy.value = key
  try {
    const result = await postSamplingAction(currentRef.value, action, body)
    showBanner(result)
    if (result.ok) await loadDetail()
    return result
  } catch (error) {
    const result: WorkflowResult = { ok: false, message: errMsg(error) }
    banner.value = { ok: false, text: result.message }
    return result
  } finally {
    busy.value = ''
  }
}

function doHandback(): Promise<WorkflowResult> {
  return runAction('handback', 'handback', { by: actor.value })
}

function doAdoptSegmented(): Promise<WorkflowResult> {
  return runAction('seg', 'adopt-segmented', { adopted_by: actor.value })
}

function doAdoptWhole(): Promise<WorkflowResult> {
  return runAction('whole', 'adopt-whole', { adopted_by: actor.value })
}

function doConfirmBoundary(): Promise<WorkflowResult> {
  return runAction('confirm', 'confirm-boundary', { reviewer: '复核员', actor: actor.value })
}

async function onDownload(format: 'json' | 'csv'): Promise<void> {
  try {
    await downloadSamplingPackage(currentRef.value, format)
    banner.value = { ok: true, text: `采样包已导出（${format.toUpperCase()}），可交外业回填。` }
  } catch (error) {
    banner.value = { ok: false, text: errMsg(error) }
  }
}

function openImport(transect = 'A'): void {
  importForm.transect = transect
  importResult.value = null
  showImport.value = true
}

function openResample(): void {
  resampleError.value = ''
  showResample.value = true
}

async function submitImport(): Promise<void> {
  importResult.value = null
  const body: Record<string, unknown> = {
    transect: importForm.transect,
    point_code: importForm.point_code,
    location: importForm.location || importForm.point_code,
    count: Number(importForm.count),
    observed_at: importForm.observed_at,
    observer: importForm.observer,
    period: importForm.period,
    credential: {
      credential_no: importForm.credential_no,
      signer: importForm.signer,
      signed_at: importForm.signed_at,
      status: importForm.credential_status || '已确认',
    },
    actor: actor.value,
  }
  busy.value = 'import'
  try {
    const result = await postSamplingAction(currentRef.value, 'import', { observations: [body] })
    importResult.value = result
    showBanner(result)
    if (result.ok) {
      showImport.value = false
      await loadDetail()
    }
  } catch (error) {
    importResult.value = { ok: false, message: errMsg(error) }
  } finally {
    busy.value = ''
  }
}

async function submitResample(): Promise<void> {
  resampleError.value = ''
  const body: Record<string, unknown> = {
    transect: 'A',
    point_code: resampleForm.point_code,
    location: resampleForm.location || resampleForm.point_code,
    count: Number(resampleForm.count),
    observed_at: resampleForm.observed_at,
    observer: resampleForm.observer,
    credential: {
      credential_no: resampleForm.credential_no,
      signer: resampleForm.signer,
      signed_at: resampleForm.signed_at,
      status: resampleForm.credential_status || '已确认',
    },
  }
  busy.value = 'resample'
  try {
    const result = await postSamplingAction(currentRef.value, 'resample', body)
    if (result.ok) {
      banner.value = { ok: true, text: result.message }
      showResample.value = false
      await loadDetail()
    } else {
      resampleError.value = result.message
    }
  } catch (error) {
    resampleError.value = errMsg(error)
  } finally {
    busy.value = ''
  }
}

watch(
  () => route.params.ref,
  (refValue) => {
    if (refValue) {
      currentRef.value = String(refValue)
      void loadDetail(String(refValue))
    }
  },
)

onMounted(async () => {
  await loadList()
  const routeRef = route.params.ref ? String(route.params.ref) : '1'
  currentRef.value = routeRef
  await loadDetail(routeRef)
})
</script>

<style scoped>
.sampling-page { display: flex; flex-direction: column; gap: 14px; }
.sp-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.sp-head h2 { margin: 0 0 4px; font-size: 20px; color: #175849; }
.sp-desc { margin: 0; color: #50665e; font-size: 13px; max-width: 720px; line-height: 1.6; }
.sp-head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.actor-pick { display: flex; align-items: center; gap: 6px; font-size: 12px; color: #50665e; }
.role-select { padding: 6px 10px; border: 1px solid #cfdbd5; border-radius: 6px; font-size: 13px; background: #fff; }
.loading-box, .card, .pkg-card, .transect-card, .notice {
  background: #fff; border: 1px solid #cfdbd5; border-radius: 10px; padding: 16px;
}
.banner { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; padding: 10px 14px; border-radius: 8px; font-size: 13px; line-height: 1.6; }
.banner-ok { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
.banner-error { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
.banner-close { border: none; background: transparent; font-size: 18px; line-height: 1; cursor: pointer; color: inherit; }
.pkg-title-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.pkg-title-row h3 { margin: 0; font-size: 17px; color: #10332a; }
.pkg-meta { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px 20px; margin: 0; }
.pkg-meta div { display: flex; gap: 8px; font-size: 13px; }
.pkg-meta dt { color: #50665e; flex-shrink: 0; }
.pkg-meta dd { margin: 0; color: #1f2937; }
.pkg-actions { display: flex; gap: 10px; margin-top: 14px; flex-wrap: wrap; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 10px; font-size: 12px; font-weight: 500; white-space: nowrap; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-warn { background: #fef3c7; color: #92400e; }
.badge-danger { background: #fee2e2; color: #991b1b; }
.badge-muted { background: #eef2f0; color: #50665e; }
.notice-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.notice h4 { margin: 0 0 8px; font-size: 14px; }
.notice p { margin: 6px 0; font-size: 13px; line-height: 1.6; }
.notice-warn { background: #fffbeb; border-color: #fcd34d; }
.notice-danger { background: #fef2f2; border-color: #fca5a5; }
.restriction-text { font-weight: 600; color: #991b1b; font-size: 14px; }
.class-list { list-style: none; padding: 0; margin: 8px 0; display: flex; gap: 8px; flex-wrap: wrap; }
.class-list li { padding: 4px 10px; border-radius: 6px; font-size: 12px; }
.cls-in { background: #dcfce7; color: #166534; }
.cls-out { background: #fee2e2; color: #991b1b; }
.text-danger { color: #b42318; font-weight: 600; }
.text-ok { color: #166534; font-weight: 600; }
.muted { color: #64748b; font-size: 12px; }
.card h4 { margin: 0 0 12px; font-size: 15px; color: #175849; }
.timeline { list-style: none; margin: 0; padding: 0; }
.tl-item { display: grid; grid-template-columns: 132px 84px 1fr; gap: 10px; padding: 8px 0; border-bottom: 1px solid #eef2f0; font-size: 13px; align-items: start; }
.tl-item:last-child { border-bottom: none; }
.tl-at { color: #64748b; font-variant-numeric: tabular-nums; }
.tl-type { display: inline-block; background: #e6ede7; color: #175849; border-radius: 4px; padding: 1px 8px; font-size: 12px; text-align: center; }
.tl-actor { margin-left: 8px; color: #64748b; font-size: 12px; }
.tl-body p { margin: 4px 0 0; color: #374151; line-height: 1.6; }
.transect-grid { display: grid; grid-template-columns: 1fr; gap: 14px; }
.transect-card { padding: 0; overflow: hidden; }
.t-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid #e6ede7; flex-wrap: wrap; }
.t-head h3 { margin: 0; font-size: 16px; color: #10332a; }
.t-name { font-size: 13px; color: #50665e; font-weight: 400; margin-left: 6px; }
.t-route { margin: 0; padding: 10px 16px 0; font-size: 12px; color: #50665e; }
.segment-row { display: flex; gap: 8px; flex-wrap: wrap; padding: 10px 16px; }
.segment-chip { font-size: 12px; padding: 3px 10px; border-radius: 12px; border: 1px solid transparent; }
.chip-in { background: #dcfce7; color: #166534; }
.chip-warn { background: #fef3c7; color: #92400e; }
.chip-out { background: #fee2e2; color: #991b1b; }
.obs-table { margin: 0 16px; width: calc(100% - 32px); }
.obs-table th, .obs-table td { font-size: 12.5px; padding: 7px 9px; vertical-align: top; }
.loc-cell { min-width: 180px; line-height: 1.5; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.nowrap { white-space: nowrap; }
.cred-cell { min-width: 150px; line-height: 1.5; }
.cred-no { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.row-out { background: #fff7f7; }
.t-actions { display: flex; gap: 10px; padding: 14px 16px; flex-wrap: wrap; align-items: center; }
.t-actions-b .muted { font-size: 12px; }
.adoption-line, .review-line { margin: 0 16px 14px; padding: 8px 12px; border-radius: 8px; font-size: 13px; }
.adoption-line { background: #dcfce7; color: #166534; }
.review-line { background: #f1f5f9; color: #334155; }
.conf-card { border: 1px solid #cfdbd5; border-radius: 10px; padding: 14px; margin-bottom: 12px; background: #fbfdfb; }
.conf-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.conf-head h5 { margin: 0; font-size: 14px; color: #10332a; }
.conf-card .data-table { margin-bottom: 8px; }
.excluded { margin-top: 8px; font-size: 12.5px; line-height: 1.8; }
.excluded-label { color: #50665e; }
.ex-tag { display: inline-block; background: #fee2e2; color: #991b1b; border-radius: 6px; padding: 2px 8px; margin: 2px 4px 2px 0; }
.idem-line { margin: 8px 0 0; font-family: ui-monospace, monospace; font-size: 11.5px; word-break: break-all; }
.audit-list { margin: 0; padding-left: 18px; font-size: 13px; line-height: 1.9; }
.modal-wide { width: min(760px, 100%); }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px; margin: 12px 0; }
.form-grid label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #50665e; }
.form-grid input, .form-grid select { padding: 7px 10px; border: 1px solid #cfdbd5; border-radius: 6px; font-size: 13px; }
.span-2 { grid-column: span 2; }
.modal-actions { justify-content: flex-end; margin-top: 12px; }
.reject-list { margin: 6px 0 0; padding-left: 18px; }
@media (max-width: 900px) {
  .notice-grid, .pkg-meta, .form-grid { grid-template-columns: 1fr; }
  .span-2 { grid-column: span 1; }
  .tl-item { grid-template-columns: 1fr; gap: 2px; }
}
</style>
