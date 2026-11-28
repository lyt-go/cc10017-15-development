<template>
  <section class="page">
    <header class="page-head">
      <div>
        <h2>容器交割账</h2>
        <p class="page-desc">
          岩样送鉴定与土样送检共用留样容器时，逐件登记留存与归还。送检老师借箱前先看这一格还有哪一件必须留存。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="reload" type="button" @click="reload">刷新台账</button>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>项目编号</span>
        <input v-model="filters.项目编号" data-testid="filter-project" placeholder="按项目编号检索" />
      </label>
      <label class="filter-item">
        <span>钻孔编号</span>
        <input v-model="filters.钻孔编号" data-testid="filter-borehole" placeholder="按钻孔编号检索" />
      </label>
      <label class="filter-item">
        <span>箱位编号</span>
        <input v-model="filters.箱位编号" data-testid="filter-box" placeholder="按箱位编号检索" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" type="button" @click="resetFilters">重置条件</button>
    </form>

    <p v-if="scopeHint" class="scope-hint" data-testid="scope-hint">{{ scopeHint }}</p>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">交割单</span>
        <strong class="stat-value">{{ handovers.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">未返还实物</span>
        <strong class="stat-value">{{ unreturned.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">托位被占用</span>
        <strong class="stat-value">{{ occupiedSlots }}</strong>
      </article>
    </div>

    <h3 class="section-title">箱位托位</h3>
    <table class="data-table" data-testid="slot-table">
      <thead>
        <tr>
          <th>项目编号</th><th>钻孔编号</th><th>箱位编号</th>
          <th>托位状态</th><th>托位归属样品</th><th>占用经办人</th>
          <th>调阅状态</th><th>状态检查</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in slots" :key="row.id" :data-testid="`slot-${row.id}`">
          <td>{{ row.项目编号 }}</td>
          <td>{{ row.钻孔编号 }}</td>
          <td>{{ row.箱位编号 }}</td>
          <td>{{ row.托位状态 }}</td>
          <td>{{ row.托位归属样品编号 || '—' }}</td>
          <td>{{ row.占用经办人 || '—' }}</td>
          <td>{{ row.调阅状态 }}</td>
          <td :class="row.箱位状态一致 ? '' : 'error-text'">
            {{ row.箱位状态一致 ? '一致' : '冲突：可分配却有生效调阅' }}
          </td>
        </tr>
        <tr v-if="!slots.length">
          <td colspan="8" class="empty-state">该范围内没有箱位台账</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">逐件交割账</h3>
    <table class="data-table" data-testid="handover-table">
      <thead>
        <tr>
          <th>交割单号</th><th>箱位/存放格</th><th>样品</th>
          <th>留存/已还</th><th>托位</th><th>复核</th><th>清点</th>
          <th>原始取样孔</th><th>状态</th><th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in handovers" :key="row.id" :data-testid="`handover-${row.id}`">
          <td>{{ row.交割单号 }}</td>
          <td>{{ row.箱位编号 }} / {{ row.存放格 }}</td>
          <td>{{ row.样品编号 }}（{{ row.样品类型 }}）</td>
          <td>{{ row.留存件数 }} / {{ row.已返还件数 }}</td>
          <td>{{ row.托位状态 }}</td>
          <td>{{ row.复核状态 }}</td>
          <td>{{ row.清点状态 }}</td>
          <td>{{ row.原始取样孔 }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in actionsFor(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`act-${row.id}-${action}`"
              @click="openAction(row, action)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!handovers.length">
          <td colspan="10" class="empty-state">该范围内没有交割单</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">未返还实物追溯</h3>
    <table class="data-table" data-testid="unreturned-table">
      <thead>
        <tr>
          <th>交割单号</th><th>样品</th><th>项目/钻孔/箱位</th>
          <th>存放格</th><th>未返还</th><th>原始取样孔</th><th>取样深度(m)</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in unreturned" :key="row.交割单号" :data-testid="`unreturned-${row.交割单号}`">
          <td>{{ row.交割单号 }}</td>
          <td>{{ row.样品编号 }}（{{ row.样品类型 }}）</td>
          <td>{{ row.项目编号 }} / {{ row.钻孔编号 }} / {{ row.箱位编号 }}</td>
          <td>{{ row.存放格 }}</td>
          <td>{{ row.未返还件数 }}</td>
          <td>{{ row.原始取样孔 }}</td>
          <td>{{ row['取样深度(m)'] }}</td>
        </tr>
        <tr v-if="!unreturned.length">
          <td colspan="7" class="empty-state">没有未返还实物</td>
        </tr>
      </tbody>
    </table>

    <footer class="page-foot">
      <span v-if="receiptMessage" :class="receiptOk ? '' : 'error-text'" data-testid="receipt">
        {{ receiptMessage }}
      </span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="pending" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pending.action }} · {{ pending.row.样品编号 }}</h3>
        <p class="page-desc">{{ pendingHint }}</p>
        <label v-if="needsSlotScope" class="create-field">
          <span>项目编号</span>
          <input v-model="actionValues.项目编号" data-testid="action-project" />
        </label>
        <label v-if="needsSlotScope" class="create-field">
          <span>钻孔编号</span>
          <input v-model="actionValues.钻孔编号" data-testid="action-borehole" />
        </label>
        <label v-if="needsSlotScope" class="create-field">
          <span>箱位编号</span>
          <input v-model="actionValues.箱位编号" data-testid="action-box" />
        </label>
        <label v-if="pending.action === '归还'" class="create-field">
          <span>归还流水号（同一笔只结算一次）</span>
          <input v-model="actionValues.归还流水号" data-testid="action-flow" required />
        </label>
        <label v-if="pending.action === '归还'" class="create-field">
          <span>归还件数</span>
          <input v-model="actionValues.件数" data-testid="action-pieces" type="number" min="1" />
        </label>
        <label class="create-field">
          <span>经办人</span>
          <input v-model="actionValues.经办人" data-testid="action-operator" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pending = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="submitting">
            {{ submitting ? '提交中…' : '确认执行' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  listHandovers,
  listSlots,
  listUnreturned,
  runHandoverAction,
} from '@/api/backend-service'
import type { HandoverRow, SlotRow, UnreturnedRow } from '@/api/backend-service'

const filters = ref<Record<string, string>>({ 项目编号: '', 钻孔编号: '', 箱位编号: '' })
const handovers = ref<HandoverRow[]>([])
const slots = ref<SlotRow[]>([])
const unreturned = ref<UnreturnedRow[]>([])
const errorMessage = ref('')
const receiptMessage = ref('')
const receiptOk = ref(true)
const pending = ref<{ row: HandoverRow; action: string } | null>(null)
const actionValues = ref<Record<string, string>>({})
const submitting = ref(false)

const occupiedSlots = computed(
  () => slots.value.filter((row) => row.托位状态 === '已占用').length,
)
const scopeHint = computed(() => {
  const parts = [filters.value.项目编号, filters.value.钻孔编号, filters.value.箱位编号]
  if (!parts.some(Boolean)) return '交割范围按项目 + 钻孔 + 箱位三键限定；只填箱位不会跨项目释放同号箱。'
  return ''
})
const needsSlotScope = computed(() =>
  ['申请占用公用托位', '释放公用托位', '送检登记'].includes(pending.value?.action ?? ''),
)
const pendingHint = computed(() => {
  const action = pending.value?.action
  if (action === '申请占用公用托位') {
    return '清点未回复前托位不释放；范围需与交割单完全一致。'
  }
  if (action === '送检登记') {
    return '土样送检登记会消费容器交割账，确认本次能否借用公用托位。'
  }
  if (action === '归还') {
    return '按归还流水幂等结算箱位；少返一件按部分归还处理。'
  }
  return '动作会写入交割账并留下回执。'
})

function actionsFor(row: HandoverRow): string[] {
  const actions: string[] = []
  if (row.样品类型 === '岩样' && row.复核状态 !== '已提交') actions.push('提交复核')
  if (row.复核状态 === '已提交' || row.样品类型 === '土样') {
    if (row.status !== '已归还') actions.push(row.样品类型 === '土样' ? '送检登记' : '申请占用公用托位')
  }
  if (row.status !== '已归还') {
    actions.push('归还', '发样', '批次重算')
    if (row.托位状态 === '已占用') actions.push('释放公用托位')
  }
  return [...new Set(actions)]
}

function openAction(row: HandoverRow, action: string) {
  pending.value = { row, action }
  receiptMessage.value = ''
  actionValues.value = {
    项目编号: row.项目编号,
    钻孔编号: row.钻孔编号,
    箱位编号: row.箱位编号,
    经办人: String(row.借箱人 || '保管员'),
    件数: String(Math.max(Number(row.留存件数) - Number(row.已返还件数), 1)),
  }
}

async function submitAction() {
  if (!pending.value) return
  submitting.value = true
  errorMessage.value = ''
  try {
    const { row, action } = pending.value
    const result = await runHandoverAction(row.id, action, actionValues.value)
    receiptOk.value = result.ok
    receiptMessage.value = describe(result)
    pending.value = result.ok ? null : pending.value
    await reload()
  } catch (error) {
    receiptOk.value = false
    receiptMessage.value = error instanceof Error ? error.message : '交割动作执行失败'
  } finally {
    submitting.value = false
  }
}

function describe(receipt: { ok: boolean; message: string; details?: Record<string, unknown> | null }) {
  const details = receipt.details ?? {}
  const extras: string[] = []
  if ('释放是否完成' in details) extras.push(`释放是否完成：${details['释放是否完成'] ? '是' : '否'}`)
  if ('未返还件数' in details) extras.push(`未返还：${details['未返还件数']}件`)
  if ('托位归属' in details) extras.push(`托位归属：${details['托位归属']}`)
  if ('本次借用结果' in details) extras.push(`本次借用：${details['本次借用结果']}`)
  if ('箱位结算' in details) extras.push(`箱位：${details['箱位结算']}`)
  if ('保管员安排' in details) extras.push(String(details['保管员安排']))
  if ('另一经办人可继续办理' in details) extras.push(String(details['另一经办人可继续办理']))
  return [receipt.message, ...extras].join('；')
}

function resetFilters() {
  filters.value = { 项目编号: '', 钻孔编号: '', 箱位编号: '' }
  void reload()
}

function activeFilters() {
  return Object.fromEntries(
    Object.entries(filters.value).filter(([, value]) => value.trim()),
  )
}

async function reload() {
  errorMessage.value = ''
  try {
    const query = activeFilters()
    const [handoverPayload, slotPayload, unreturnedPayload] = await Promise.all([
      listHandovers(query),
      listSlots(query),
      listUnreturned(query),
    ])
    handovers.value = handoverPayload.items
    slots.value = slotPayload.items
    unreturned.value = unreturnedPayload.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '容器交割账读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.section-title { font-size: 14px; margin: 18px 0 8px; }
.scope-hint { font-size: 12px; color: var(--muted); margin: 0 0 8px; }
</style>
