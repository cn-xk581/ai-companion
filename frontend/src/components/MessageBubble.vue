<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api'
import { onSpeechStop, playSpeech, stopSpeech } from '../speech'

const props = defineProps({
  role: { type: String, required: true },
  content: { type: String, default: '' },
  timestamp: { type: String, default: '' },
  name: { type: String, default: '' },
  avatar: { type: String, default: '' },
  characterId: { type: Number, default: 0 },
  voiceId: { type: String, default: '' },
  sessionId: { type: String, default: '' },
  autoSpeak: { type: Boolean, default: false },
})

const isMe = computed(() => props.role === 'user')
const loading = ref(false)
const speaking = ref(false)
const speechError = ref('')
let offStop = null

async function speak() {
  if (loading.value || !props.content.trim()) return
  loading.value = true
  speechError.value = ''
  try {
    const res = await api.synthesizeSpeech({
      text: props.content,
      characterId: props.characterId || null,
      sessionId: props.sessionId || null,
      voiceId: props.voiceId || null,
    })
    playSpeech(res.url, () => { speaking.value = false })
    speaking.value = true
  } catch (e) {
    speaking.value = false
    speechError.value = e.message || '语音合成失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  offStop = onSpeechStop(() => { speaking.value = false })
  if (props.autoSpeak && !isMe.value) setTimeout(speak, 400)
})
onUnmounted(() => {
  if (offStop) offStop()
  stopSpeech()
  speaking.value = false
})
const time = computed(() => {
  if (!props.timestamp) return ''
  const d = new Date(props.timestamp)
  if (Number.isNaN(d.getTime())) return ''
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
})
</script>

<template>
  <div class="msg" :class="isMe ? 'is-me' : 'is-her'">
    <span class="avatar">
      <img v-if="!isMe && avatar" :src="avatar" alt="" />
      <span v-else class="serif">{{ isMe ? '我' : (name || '柔').slice(0, 1) }}</span>
    </span>
    <div class="body">
      <div class="bubble">
        <span class="text">{{ content }}</span>
      </div>
      <div class="under">
        <time v-if="time" class="time num">{{ time }}</time>
        <button
          v-if="!isMe && content"
          class="speak"
          type="button"
          :disabled="loading || speaking"
          :aria-label="speaking ? '正在播放' : '转成语音'"
          @click="speak"
        >
          {{ loading ? '…' : speaking ? '播放中' : '语音' }}
        </button>
        <span v-if="speechError" class="speak-err" :title="speechError">{{ speechError }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.msg {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 16px;
  padding: 0 clamp(16px, 4vw, 34px);
}
.is-me {
  flex-direction: row-reverse;
}
.avatar {
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  overflow: hidden;
  background: var(--paper);
  color: var(--paper-ink);
  font-size: 15px;
  user-select: none;
}
.avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.is-me .avatar {
  background: var(--me-bg);
  color: var(--me-ink);
}
.body {
  display: flex;
  flex-direction: column;
  max-width: min(68%, 62ch);
  min-width: 0;
}
.is-me .body {
  align-items: flex-end;
}
.bubble {
  padding: 9px 13px;
  word-break: break-word;
}
.is-her .bubble {
  background: var(--paper);
  color: var(--paper-ink);
  border-radius: 3px 13px 13px 13px;
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.25) inset, 0 2px 10px rgba(0, 0, 0, 0.14);
}
[data-theme='day'] .is-her .bubble {
  box-shadow: inset 0 0 0 1px rgba(27, 33, 30, 0.07), 0 1px 2px rgba(27, 33, 30, 0.06);
}
.is-me .bubble {
  background: var(--me-bg);
  color: var(--me-ink);
  border-radius: 13px 3px 13px 13px;
}
.text {
  display: block;
  font-size: var(--step-1);
  line-height: 1.68;
  white-space: pre-wrap;
}
.under {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
}
.time {
  font-size: var(--step--1);
  color: var(--text-3);
}
.speak {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: var(--text-3);
  box-shadow: inset 0 0 0 1px var(--line);
}
.speak:hover { color: var(--text); background: var(--line-soft); }
.speak:disabled { opacity: 0.6; }
.speak-err {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--bad);
}
</style>
