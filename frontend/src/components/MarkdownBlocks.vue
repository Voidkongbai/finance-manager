<script setup lang="ts">
import { computed } from 'vue'
import { parseMarkdown, type InlineSpan, type MarkdownBlock } from '../utils/markdown'

const props = defineProps<{ content: string }>()
const blocks = computed(() => parseMarkdown(props.content || ''))

function isCompactKvList(block: MarkdownBlock): boolean {
  if (block.type !== 'list' || block.ordered) return false
  if (block.items.length < 2 || block.items.length > 12) return false
  return block.items.every((item: InlineSpan[]) => {
    const text = item
      .map((s) => s.text)
      .join('')
      .trim()
    return (
      text.length > 0 &&
      text.length <= 56 &&
      !text.includes('。') &&
      /^[^:：]{1,12}[:：]\s*\S/.test(text)
    )
  })
}
</script>

<template>
  <div class="agent-md">
    <template v-for="(block, idx) in blocks" :key="idx">
      <h4 v-if="block.type === 'heading'" class="agent-md-h">
        <template v-for="(span, si) in block.spans" :key="si">
          <strong v-if="span.type === 'bold'">{{ span.text }}</strong>
          <code v-else-if="span.type === 'code'">{{ span.text }}</code>
          <a
            v-else-if="span.type === 'link' && span.href"
            class="agent-md-link"
            :href="span.href"
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ span.text }}
          </a>
          <template v-else>{{ span.text }}</template>
        </template>
      </h4>
      <p v-else-if="block.type === 'paragraph'" class="agent-md-p">
        <template v-for="(span, si) in block.spans" :key="si">
          <strong v-if="span.type === 'bold'">{{ span.text }}</strong>
          <code v-else-if="span.type === 'code'">{{ span.text }}</code>
          <a
            v-else-if="span.type === 'link' && span.href"
            class="agent-md-link"
            :href="span.href"
            target="_blank"
            rel="noopener noreferrer"
          >
            {{ span.text }}
          </a>
          <template v-else>{{ span.text }}</template>
        </template>
      </p>
      <component
        :is="block.ordered ? 'ol' : 'ul'"
        v-else-if="block.type === 'list'"
        class="agent-md-list"
        :class="{ 'agent-md-kv-list': isCompactKvList(block) }"
      >
        <li v-for="(item, li) in block.items" :key="li">
          <template v-for="(span, si) in item" :key="si">
            <strong v-if="span.type === 'bold'">{{ span.text }}</strong>
            <code v-else-if="span.type === 'code'">{{ span.text }}</code>
            <a
              v-else-if="span.type === 'link' && span.href"
              class="agent-md-link"
              :href="span.href"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ span.text }}
            </a>
            <template v-else>{{ span.text }}</template>
          </template>
        </li>
      </component>
      <pre
        v-else-if="block.type === 'code'"
        class="agent-md-code"
      ><code>{{ block.code }}</code></pre>
      <div v-else-if="block.type === 'table'" class="table-wrap agent-md-table-wrap">
        <table class="agent-md-table">
          <thead>
            <tr>
              <th v-for="(cell, ci) in block.headers" :key="ci">
                <template v-for="(span, si) in cell" :key="si">
                  <strong v-if="span.type === 'bold'">{{ span.text }}</strong>
                  <code v-else-if="span.type === 'code'">{{ span.text }}</code>
                  <a
                    v-else-if="span.type === 'link' && span.href"
                    class="agent-md-link"
                    :href="span.href"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {{ span.text }}
                  </a>
                  <template v-else>{{ span.text }}</template>
                </template>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, ri) in block.rows" :key="ri">
              <td v-for="(cell, ci) in row" :key="ci">
                <template v-for="(span, si) in cell" :key="si">
                  <strong v-if="span.type === 'bold'">{{ span.text }}</strong>
                  <code v-else-if="span.type === 'code'">{{ span.text }}</code>
                  <a
                    v-else-if="span.type === 'link' && span.href"
                    class="agent-md-link"
                    :href="span.href"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {{ span.text }}
                  </a>
                  <template v-else>{{ span.text }}</template>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>
