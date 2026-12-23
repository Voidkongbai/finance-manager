import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { parseMarkdown } from '../src/utils/markdown'
import MarkdownBlocks from '../src/components/MarkdownBlocks.vue'
import AgentChat from '../src/components/AgentChat.vue'
import AgentSettingsModal from '../src/components/AgentSettingsModal.vue'
import SecurityView from '../src/views/SecurityView.vue'
import { agent, resetAgentState } from '../src/composables/agent'

describe('Agent Markdown 与交互卡片', () => {
  it('安全解析标题、加粗、行内代码、列表与表格且不执行 HTML', () => {
    const src = [
      '### 本月总结',
      '总支出 **120.50**，主分类 `餐饮`。',
      '- 零钱通：3.00',
      '- 余额宝：<img src=x onerror=alert(1)>',
      '',
      '| 分类 | 金额 |',
      '| --- | --- |',
      '| 餐饮 | 88.00 |',
    ].join('\n')
    const blocks = parseMarkdown(src)
    expect(blocks.map((b) => b.type)).toEqual(['heading', 'paragraph', 'list', 'table'])
    const wrapper = mount(MarkdownBlocks, { props: { content: src } })
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('table').text()).toContain('88.00')
    expect(wrapper.text()).toContain('<img src=x onerror=alert(1)>')

    const kvWrapper = mount(MarkdownBlocks, {
      props: {
        content: [
          '- 账本：老婆',
          '- 流水：2026-12-18 收入 ¥174.75（零钱通、分类「收」、备注「微信收到」）',
          '- 操作：作废',
          '- 原因：用户要求作废',
        ].join('\n'),
      },
    })
    expect(kvWrapper.find('.agent-md-kv-list').exists()).toBe(true)

    const longListWrapper = mount(MarkdownBlocks, {
      props: { content: '- 本月餐饮支出占比最高，建议适当控制外食频次\n- 下周有三笔周期账单待扣' },
    })
    expect(longListWrapper.find('.agent-md-kv-list').exists()).toBe(false)
  })

  it('渲染未配置引导、已记账撤销卡与待确认提案卡', async () => {
    resetAgentState()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: false,
              env_ready: false,
              config_error: '',
              base_url: '',
              api_format: 'auto',
              model: '',
              default_model: '',
              has_key: false,
              key_hint: '',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: 'http://127.0.0.1:7897',
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(
          JSON.stringify({
            summary: '',
            compaction_count: 0,
            context_tokens: 1200,
            context_limit: 200000,
            updated_at: null,
            messages: [
              {
                id: 1,
                role: 'assistant',
                content: '已处理以下财务事项：',
                tool_steps: [{ name: 'record_transactions', label: '记录财务流水', ok: true }],
                cards: [
                  {
                    type: 'transaction_recorded',
                    ledger_id: 'l1',
                    ledger_name: '日常账本',
                    currency: 'CNY',
                    transaction_id: 'tx1',
                    kind: 'expense',
                    kind_label: '支出',
                    date: '2026-12-12',
                    amount: '3.00',
                    category_name: '水果',
                    account_text: '零钱通',
                    memo: '水果',
                    status: 'active',
                  },
                  {
                    type: 'pending_action',
                    action_id: 'act1',
                    action_type: 'reconcile_account_balance',
                    status: 'pending',
                    title: '待确认对账补差 · 零钱通',
                    subtitle: '39.75 → 50.00（差额 +10.25 CNY）',
                    details: ['目标账本：日常账本'],
                  },
                  {
                    type: 'pending_action',
                    action_id: 'act2',
                    action_type: 'void_transaction',
                    status: 'executed',
                    title: '待确认作废流水 · 老婆',
                    subtitle: '2026-12-18 · 收入 CNY 174.75',
                    details: ['原流水：收 · 微信收到', '作废原因：用户要求作废'],
                  },
                ],
                created_at: '2026-12-12T10:00:00Z',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/transactions', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(agent.loaded).toBe(true))

    expect(wrapper.find('.agent-setup-banner').exists()).toBe(true)
    expect(wrapper.find('.agent-bubble-with-cards').exists()).toBe(true)
    expect(wrapper.find('.agent-card-tx').text()).toContain('日常账本 · 支出')
    expect(wrapper.find('.agent-card-tx').text()).toContain('已入账')
    expect(wrapper.find('.agent-card-tx').text()).toContain('3.00')
    expect(wrapper.find('.agent-card-tx').text()).toContain('一键撤销')
    const pendingCards = wrapper.findAll('.agent-card-pending')
    expect(pendingCards).toHaveLength(2)
    expect(pendingCards[0].text()).toContain('待确认对账补差 · 零钱通')
    expect(pendingCards[0].text()).toContain('确认执行')
    expect(pendingCards[0].find('.agent-card-inline-meta').exists()).toBe(true)
    expect(pendingCards[1].find('.agent-card-title').text()).toBe('作废流水 · 老婆')
    expect(pendingCards[1].text()).toContain('已执行')
    expect(pendingCards[1].find('.agent-card-inline-meta').exists()).toBe(true)
    vi.unstubAllGlobals()
  })

  it('设置弹窗由本地 .env 托管，不渲染接口地址与 API Key 输入框', async () => {
    resetAgentState()
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function () {
        this.setAttribute('open', '')
      }
    }
    if (!HTMLDialogElement.prototype.close) {
      HTMLDialogElement.prototype.close = function () {
        this.removeAttribute('open')
      }
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.deepseek.com/v1',
              api_format: 'openai',
              model: 'deepseek-chat',
              default_model: 'deepseek-chat',
              has_key: true,
              key_hint: 'sk-••••9876',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: 'http://127.0.0.1:7897',
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      ),
    )
    agent.settingsOpen = true
    agent.settingsTab = 'provider'
    agent.config = {
      configured: true,
      env_ready: true,
      config_error: '',
      base_url: 'https://api.deepseek.com/v1',
      api_format: 'openai',
      model: 'deepseek-chat',
      default_model: 'deepseek-chat',
      has_key: true,
      key_hint: 'sk-••••9876',
      use_proxy: false,
      write_mode: 'smart',
      context_limit: 200000,
      allow_local_llm: false,
      proxy_default: 'http://127.0.0.1:7897',
      updated_at: null,
    }
    const wrapper = mount(AgentSettingsModal)
    expect(wrapper.find('input[name="base_url"]').exists()).toBe(false)
    expect(wrapper.find('input[name="api_key"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('https://api.deepseek.com/v1')
    expect(wrapper.text()).toContain('sk-••••9876')
    vi.unstubAllGlobals()
  })

  it('未获回复或流式报错时显示错误并支持一键重新发送（不重复用户消息）', async () => {
    resetAgentState()
    const chatBodies: Record<string, unknown>[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.deepseek.com/v1',
              api_format: 'openai',
              model: 'deepseek-chat',
              default_model: 'deepseek-chat',
              has_key: true,
              key_hint: 'sk-••••9876',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: 'http://127.0.0.1:7897',
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/session')) {
          return new Response(
            JSON.stringify({
              summary: '',
              compaction_count: 0,
              context_tokens: 500,
              context_limit: 200000,
              updated_at: null,
              messages: [
                {
                  id: 128,
                  role: 'user',
                  content: '我现在还有多少钱',
                  tool_steps: [],
                  cards: [],
                  created_at: '2026-12-18T14:35:15Z',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/chat')) {
          chatBodies.push(JSON.parse(String(init?.body || '{}')))
          const sse = [
            'data: {"type":"user_saved","id":128,"created_at":"2026-12-18T14:35:15Z"}\n\n',
            'data: {"type":"text_delta","text":"你当前总余额为 39.75 元。"}\n\n',
            'data: {"type":"done","message":{"id":129,"role":"assistant","content":"你当前总余额为 39.75 元。","tool_steps":[],"cards":[],"created_at":"2026-12-18T14:35:25Z"},"context_tokens":600,"context_limit":200000,"mutated":false}\n\n',
          ].join('')
          return new Response(sse, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          })
        }
        return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/transactions', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(agent.loaded).toBe(true))

    const retryBtn = wrapper
      .findAll('.agent-msg-error button')
      .find((b) => b.text().includes('重新发送'))
    expect(retryBtn).toBeDefined()
    await retryBtn!.trigger('click')
    await vi.waitFor(() => expect(agent.streaming).toBe(false))

    expect(chatBodies).toHaveLength(1)
    expect(chatBodies[0].retry_last).toBe(true)
    expect(agent.messages.filter((m) => m.role === 'user')).toHaveLength(1)
    expect(wrapper.text()).toContain('39.75')
    vi.unstubAllGlobals()
  })

  it('记账出卡后出错时保留卡片，点击重新发送后原地续跑且卡片不消失', async () => {
    resetAgentState()
    const chatBodies: Record<string, unknown>[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.deepseek.com/v1',
              api_format: 'openai',
              model: 'deepseek-chat',
              default_model: 'deepseek-chat',
              has_key: true,
              key_hint: 'sk-••••9876',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: 'http://127.0.0.1:7897',
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/session')) {
          return new Response(
            JSON.stringify({
              summary: '',
              compaction_count: 0,
              context_tokens: 500,
              context_limit: 200000,
              updated_at: null,
              messages: [
                {
                  id: 201,
                  role: 'user',
                  content: '零钱通午饭15.5',
                  tool_steps: [],
                  cards: [],
                  created_at: '2026-12-20T05:00:00Z',
                },
                {
                  id: 'incomplete-203',
                  role: 'assistant',
                  content: '',
                  tool_steps: [{ name: 'record_transactions', label: '记录财务流水', ok: true }],
                  cards: [
                    {
                      type: 'transaction_recorded',
                      ledger_id: 'l1',
                      ledger_name: '日常',
                      currency: 'CNY',
                      transaction_id: 'tx-155',
                      kind: 'expense',
                      kind_label: '支出',
                      date: '2026-12-20',
                      amount: '15.50',
                      category_name: '餐饮日常',
                      account_text: '零钱通',
                      memo: '午饭',
                      status: 'active',
                    },
                  ],
                  created_at: '2026-12-20T05:00:01Z',
                  error:
                    '已执行财务工具并保留结果卡片，但生成最终回复时中断，可点击重新发送继续完成回复。',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/chat')) {
          chatBodies.push(JSON.parse(String(init?.body || '{}')))
          const sse = [
            'data: {"type":"user_saved","id":201,"created_at":"2026-12-20T05:00:00Z"}\n\n',
            'data: {"type":"text_delta","text":"已为你记好 15.50 元午饭支出。"}\n\n',
            'data: {"type":"done","message":{"id":204,"role":"assistant","content":"已为你记好 15.50 元午饭支出。","tool_steps":[{"name":"record_transactions","label":"记录财务流水","ok":true}],"cards":[{"type":"transaction_recorded","ledger_id":"l1","ledger_name":"日常","currency":"CNY","transaction_id":"tx-155","kind":"expense","kind_label":"支出","date":"2026-12-20","amount":"15.50","category_name":"餐饮日常","account_text":"零钱通","memo":"午饭","status":"active"}],"created_at":"2026-12-20T05:00:10Z"},"context_tokens":620,"context_limit":200000,"mutated":true}\n\n',
          ].join('')
          return new Response(sse, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          })
        }
        return new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/transactions', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(agent.loaded).toBe(true))

    // 刷新后卡片与错误重试按钮同时存在
    expect(wrapper.findAll('.agent-card-tx')).toHaveLength(1)
    expect(wrapper.find('.agent-card-tx').text()).toContain('15.50')
    const retryBtn = wrapper
      .findAll('.agent-msg-error button')
      .find((b) => b.text().includes('重新发送'))
    expect(retryBtn).toBeDefined()

    await retryBtn!.trigger('click')
    await vi.waitFor(() => expect(agent.streaming).toBe(false))

    // 续跑后不重复用户消息、卡片完整保留且唯一、红框消失、回复落位
    expect(chatBodies).toHaveLength(1)
    expect(chatBodies[0].retry_last).toBe(true)
    expect(agent.messages.filter((m) => m.role === 'user')).toHaveLength(1)
    expect(wrapper.findAll('.agent-card-tx')).toHaveLength(1)
    expect(wrapper.find('.agent-msg-error').exists()).toBe(false)
    expect(wrapper.text()).toContain('已为你记好 15.50 元午饭支出。')
    vi.unstubAllGlobals()
  })

  it('支持在聊天窗口上传图片并在仅传图无文字时直接发送与展示', async () => {
    resetAgentState()
    const chatBodies: Record<string, unknown>[] = []
    const pngBase64 =
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII='
    const pngBytes = Uint8Array.from(atob(pngBase64), (ch) => ch.charCodeAt(0))

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.openai.com/v1',
              api_format: 'openai',
              model: 'gpt-4o-mini',
              default_model: 'gpt-4o-mini',
              has_key: true,
              key_hint: 'sk-••••9876',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: 'http://127.0.0.1:7897',
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/session')) {
          return new Response(
            JSON.stringify({
              summary: '',
              compaction_count: 0,
              context_tokens: 0,
              context_limit: 200000,
              updated_at: null,
              messages: [],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/chat')) {
          chatBodies.push(JSON.parse(String(init?.body || '{}')))
          const sse = [
            'data: {"type":"user_saved","id":301,"created_at":"2026-12-20T06:00:00Z"}\n\n',
            'data: {"type":"text_delta","text":"已识别微信零钱通餐饮支出 18.00 元。"}\n\n',
            'data: {"type":"done","message":{"id":302,"role":"assistant","content":"已识别微信零钱通餐饮支出 18.00 元。","tool_steps":[],"cards":[],"created_at":"2026-12-20T06:00:05Z"},"context_tokens":1500,"context_limit":200000,"mutated":false}\n\n',
          ].join('')
          return new Response(sse, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          })
        }
        return new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/transactions', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(agent.loaded).toBe(true))

    const fileInput = wrapper.find('input[type="file"]')
    expect(fileInput.exists()).toBe(true)
    const file = new File([pngBytes], 'wechat-bill.png', { type: 'image/png' })
    Object.defineProperty(fileInput.element, 'files', { value: [file], configurable: true })
    await fileInput.trigger('change')

    await vi.waitFor(() => expect(wrapper.findAll('.agent-upload-thumb')).toHaveLength(1))
    const sendBtn = wrapper.find('button[type="submit"]')
    expect(sendBtn.attributes('disabled')).toBeUndefined()

    await wrapper.find('form.agent-composer').trigger('submit')
    await vi.waitFor(() => expect(agent.streaming).toBe(false))

    expect(chatBodies).toHaveLength(1)
    expect(chatBodies[0].message).toBe('')
    expect(Array.isArray(chatBodies[0].images)).toBe(true)
    expect((chatBodies[0].images as Array<{ media_type: string }>)[0].media_type).toBe('image/png')
    expect(wrapper.findAll('.agent-msg-user .agent-msg-image-btn img')).toHaveLength(1)
    expect(wrapper.text()).toContain('已识别微信零钱通餐饮支出 18.00 元。')
    vi.unstubAllGlobals()
  })

  it('安全页支持生成与吊销 iPhone 快捷指令令牌并展示一次性明文与配置步骤', async () => {
    const tokenRows: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = (init?.method || 'GET').toUpperCase()
        if (url.endsWith('/api/auth/shortcut-tokens') && method === 'GET') {
          return new Response(JSON.stringify({ items: tokenRows }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.endsWith('/api/auth/shortcut-tokens') && method === 'POST') {
          const created = {
            id: 'tok-1',
            name: '我的 iPhone 17',
            default_ledger_id: null,
            default_ledger_name: '',
            token: 'fm_shortcut_v1_abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG',
            created_at: '2026-12-20T06:20:00Z',
            last_used_at: null,
            revoked_at: null,
            active: true,
          }
          tokenRows.splice(0, tokenRows.length, { ...created, token: undefined })
          return new Response(JSON.stringify(created), {
            status: 201,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.includes('/api/auth/shortcut-tokens/tok-1') && method === 'DELETE') {
          tokenRows[0].active = false
          return new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/security', component: SecurityView },
        { path: '/login', component: { template: '<div />' } },
      ],
    })
    await router.push('/security')
    await router.isReady()

    const wrapper = mount(SecurityView, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('暂无快捷指令令牌'))

    await wrapper.find('input[name="shortcut_token_name"]').setValue('我的 iPhone 17')
    await wrapper.find('#shortcut-token-form').trigger('submit')

    await vi.waitFor(() => expect(wrapper.find('.shortcut-secret-box').exists()).toBe(true))
    expect(wrapper.text()).toContain('fm_shortcut_v1_abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG')
    expect(wrapper.text()).toContain('/api/shortcut/bookkeep')
    expect(wrapper.findAll('.shortcut-token-item')).toHaveLength(1)

    // 点击吊销 -> 二次确认吊销
    const revokeBtn = wrapper
      .findAll('.shortcut-token-actions button')
      .find((b) => b.text().trim() === '吊销')
    await revokeBtn!.trigger('click')
    const confirmBtn = wrapper
      .findAll('.shortcut-token-actions button')
      .find((b) => b.text().trim() === '确认吊销')
    await confirmBtn!.trigger('click')

    await vi.waitFor(() => expect(wrapper.text()).toContain('已吊销该快捷指令令牌'))
    expect(wrapper.find('.shortcut-secret-box').exists()).toBe(false)
    vi.unstubAllGlobals()
  })

  it('MarkdownBlocks 安全渲染 https 链接并拦截危险协议，设置弹窗展示联网查商品状态', async () => {
    const mdWrapper = mount(MarkdownBlocks, {
      props: {
        content: [
          '参考价见 [什么值得买好价](https://www.smzdm.com/p/187650728/)。',
          '拦截危险链接：[点我](javascript:alert(1)) 与 [数据](data:text/html,hi)。',
        ].join('\n'),
      },
    })
    const links = mdWrapper.findAll('a.agent-md-link')
    expect(links).toHaveLength(1)
    expect(links[0].attributes('href')).toBe('https://www.smzdm.com/p/187650728/')
    expect(links[0].attributes('target')).toBe('_blank')
    expect(links[0].attributes('rel')).toBe('noopener noreferrer')
    expect(mdWrapper.text()).toContain('javascript:alert(1)')

    resetAgentState()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        return new Response(
          JSON.stringify({
            configured: true,
            env_ready: true,
            config_error: '',
            base_url: 'https://api.deepseek.com/v1',
            api_format: 'openai',
            model: 'deepseek-chat',
            default_model: 'deepseek-chat',
            has_key: true,
            key_hint: 'sk-••••1234',
            use_proxy: false,
            write_mode: 'smart',
            context_limit: 200000,
            allow_local_llm: false,
            proxy_default: 'http://127.0.0.1:7897',
            web_search_enabled: true,
            web_search_provider: 'Exa MCP',
            web_search_has_key: false,
            web_search_key_hint: '',
            web_search_error: '',
            updated_at: null,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    agent.settingsOpen = true
    agent.settingsTab = 'provider'
    const modalWrapper = mount(AgentSettingsModal, {
      global: { stubs: { Teleport: true } },
    })
    await vi.waitFor(() => expect(modalWrapper.text()).toContain('联网查商品'))
    expect(modalWrapper.text()).toContain('已启用 · Exa MCP（免 Key）')
    vi.unstubAllGlobals()
  })

  it('支持 URL 懒加载图片与点击顶部按钮向上分页加载更早消息', async () => {
    resetAgentState()
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.example.com/v1',
              api_format: 'openai',
              model: 'test-model',
              default_model: 'test-model',
              has_key: true,
              key_hint: 'sk-••••1234',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: null,
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('before_id=10')) {
          return new Response(
            JSON.stringify({
              summary: '',
              compaction_count: 0,
              context_tokens: 1000,
              context_limit: 200000,
              updated_at: null,
              has_more: false,
              next_before_id: null,
              messages: [
                {
                  id: 1,
                  role: 'user',
                  content: '更早的历史提问',
                  images: [],
                  tool_steps: [],
                  cards: [],
                  created_at: '2026-12-20T08:00:00Z',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(
          JSON.stringify({
            summary: '',
            compaction_count: 0,
            context_tokens: 1000,
            context_limit: 200000,
            updated_at: null,
            has_more: true,
            next_before_id: 10,
            messages: [
              {
                id: 10,
                role: 'user',
                content: '最新带图消息',
                images: [
                  {
                    media_type: 'image/png',
                    name: 'bill.png',
                    url: '/api/agent/messages/10/images/0',
                  },
                ],
                tool_steps: [],
                cards: [],
                created_at: '2026-12-22T08:00:00Z',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(wrapper.text()).toContain('最新带图消息'))

    const img = wrapper.find('.agent-msg-image-btn img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('/api/agent/messages/10/images/0')
    expect(img.attributes('loading')).toBe('lazy')

    const loadMoreBtn = wrapper.find('.agent-load-more-btn')
    expect(loadMoreBtn.exists()).toBe(true)
    await loadMoreBtn.trigger('click')

    await vi.waitFor(() => expect(wrapper.text()).toContain('更早的历史提问'))
    expect(requestedUrls.some((u) => u.includes('/api/agent/session?before_id=10'))).toBe(true)
    expect(agent.messages.map((m) => m.id)).toEqual([1, 10])
    expect(wrapper.find('.agent-load-more-btn').exists()).toBe(false)

    // 滚动测试：初始在底部时不显示「回到底部」按钮；向上滚动后显示，点击后滚底并隐藏
    const listEl = wrapper.find('.agent-messages').element as HTMLDivElement
    Object.defineProperty(listEl, 'scrollHeight', { configurable: true, value: 1200 })
    Object.defineProperty(listEl, 'clientHeight', { configurable: true, value: 400 })
    listEl.scrollTop = 800
    await wrapper.find('.agent-messages').trigger('scroll')
    expect(wrapper.find('.agent-scroll-bottom-btn').exists()).toBe(false)

    listEl.scrollTop = 200
    await wrapper.find('.agent-messages').trigger('scroll')
    const backBtn = wrapper.find('.agent-scroll-bottom-btn')
    expect(backBtn.exists()).toBe(true)

    await backBtn.trigger('click')
    expect(listEl.scrollTop).toBe(1200)
    expect(wrapper.find('.agent-scroll-bottom-btn').exists()).toBe(false)
    vi.unstubAllGlobals()
  })

  it('支持通过聊天栏思考强度按钮与设置弹窗切换思考强度并默认跟随 .env', async () => {
    resetAgentState()
    const putBodies: Array<Record<string, unknown>> = []
    let currentOverride = ''
    const defaultEffort = 'low'

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = (init?.method || 'GET').toUpperCase()
        if (url.includes('/api/agent/config') && method === 'PUT') {
          const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>
          putBodies.push(body)
          if (typeof body.reasoning_effort === 'string') {
            currentOverride = body.reasoning_effort
          }
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.deepseek.com/v1',
              api_format: 'openai',
              model: 'deepseek-reasoner',
              default_model: 'deepseek-reasoner',
              reasoning_effort: currentOverride || defaultEffort,
              reasoning_effort_override: currentOverride,
              default_reasoning_effort: defaultEffort,
              has_key: true,
              key_hint: 'sk-••••1234',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: null,
              updated_at: '2026-12-23T13:45:00Z',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/api/agent/config')) {
          return new Response(
            JSON.stringify({
              configured: true,
              env_ready: true,
              config_error: '',
              base_url: 'https://api.deepseek.com/v1',
              api_format: 'openai',
              model: 'deepseek-reasoner',
              default_model: 'deepseek-reasoner',
              reasoning_effort: currentOverride || defaultEffort,
              reasoning_effort_override: currentOverride,
              default_reasoning_effort: defaultEffort,
              has_key: true,
              key_hint: 'sk-••••1234',
              use_proxy: false,
              write_mode: 'smart',
              context_limit: 200000,
              allow_local_llm: false,
              proxy_default: null,
              updated_at: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response(
          JSON.stringify({
            summary: '',
            compaction_count: 0,
            context_tokens: 0,
            context_limit: 200000,
            updated_at: null,
            messages: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/agent', component: { template: '<div />' } },
      ],
    })
    await router.push('/agent')
    await router.isReady()

    const wrapper = mount(AgentChat, { global: { plugins: [router] } })
    await vi.waitFor(() => expect(agent.loaded).toBe(true))

    const effortBtn = wrapper.find('.agent-effort-btn')
    expect(effortBtn.exists()).toBe(true)
    expect(effortBtn.text()).toContain('思考：低')
    expect(effortBtn.classes()).not.toContain('custom')

    await effortBtn.trigger('click')
    const options = wrapper.findAll('.agent-effort-option')
    expect(options).toHaveLength(5)
    expect(options[0].attributes('aria-checked')).toBe('true')
    expect(options[0].text()).toContain('当前：低')

    // 切换为高强度
    await options[4].trigger('click')
    await vi.waitFor(() => expect(wrapper.find('.agent-effort-btn').text()).toContain('思考：高'))
    expect(putBodies).toHaveLength(1)
    expect(putBodies[0].reasoning_effort).toBe('high')
    expect(putBodies[0].model).toBe('')
    expect(wrapper.find('.agent-effort-btn').classes()).toContain('custom')

    // 切回跟随 .env 默认
    await wrapper.find('.agent-effort-btn').trigger('click')
    await wrapper.findAll('.agent-effort-option')[0].trigger('click')
    await vi.waitFor(() => expect(wrapper.find('.agent-effort-btn').text()).toContain('思考：低'))
    expect(putBodies[1].reasoning_effort).toBe('')
    expect(wrapper.find('.agent-effort-btn').classes()).not.toContain('custom')

    // 设置弹窗展示 .env 默认思考并支持切换保存
    agent.settingsOpen = true
    agent.settingsTab = 'provider'
    const modalWrapper = mount(AgentSettingsModal, {
      global: { stubs: { Teleport: true } },
    })
    await vi.waitFor(() => expect(modalWrapper.text()).toContain('低（low）'))
    const medChip = modalWrapper
      .findAll('[aria-label="选择思考强度"] button')
      .find((b) => b.text().trim() === '中')
    expect(medChip).toBeDefined()
    await medChip!.trigger('click')
    await modalWrapper.find('#agent-provider-form').trigger('submit')
    await vi.waitFor(() => expect(putBodies).toHaveLength(3))
    expect(putBodies[2].reasoning_effort).toBe('medium')

    vi.unstubAllGlobals()
  })
})
