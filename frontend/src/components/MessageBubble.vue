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
  myAvatar: { type: String, default: '' },
  characterId: { type: Number, default: 0 },
  voiceId: { type: String, default: '' },
  sessionId: { type: String, default: '' },
  autoSpeak: { type: Boolean, default: false },
  typing: { type: Boolean, default: false },
})

const isMe = computed(() => props.role === 'user')
const displayAvatar = computed(() => (isMe.value ? props.myAvatar : props.avatar))
const loading = ref(false)
const speaking = ref(false)
const speechError = ref('')
const progress = ref(0)
const currentSec = ref(0)
const totalSec = ref(0)
let player = null
let offStop = null

function fmt(sec) {
  const total = Math.max(0, Math.floor(sec || 0))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

function onProgress(current, duration) {
  currentSec.value = current || 0
  if (duration && Number.isFinite(duration)) totalSec.value = duration
  progress.value = totalSec.value ? Math.min(100, (currentSec.value / totalSec.value) * 100) : 0
}

function seek(ev) {
  if (!player || !totalSec.value) return
  const rect = ev.currentTarget.getBoundingClientRect()
  const ratio = Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width))
  player.currentTime = ratio * totalSec.value
  player.play().catch(() => {})
}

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
    progress.value = 0
    currentSec.value = 0
    totalSec.value = res.duration_ms ? res.duration_ms / 1000 : 0
    player = playSpeech(res.url, {
      onEnd: () => { speaking.value = false },
      onProgress,
    })
    speaking.value = true
  } catch (e) {
    speaking.value = false
    speechError.value = e.message || '语音合成失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  offStop = onSpeechStop(() => {
    speaking.value = false
    currentSec.value = 0
    progress.value = 0
  })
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
      <img v-if="displayAvatar" :src="displayAvatar" alt="" />
      <span v-else class="serif">{{ isMe ? '我' : (name || '柔').slice(0, 1) }}</span>
    </span>
    <div class="body">
      <div class="bubble" :class="{ 'bubble--typing': typing }">
        <span v-if="typing" class="typing-dots" aria-label="正在输入">
          <i></i><i></i><i></i>
        </span>
        <span v-else class="text">{{ content }}</span>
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
      <div v-if="speaking || currentSec > 0" class="voice-line">
        <span class="voice-bar" @click="seek">
          <span class="voice-bar__fill" :style="{ width: progress + '%' }"></span>
        </span>
        <span class="voice-time num">{{ fmt(currentSec) }} / {{ fmt(totalSec) }}</span>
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
.voice-line {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  width: 220px;
  max-width: 100%;
}
.voice-bar {
  position: relative;
  flex: 1;
  height: 3px;
  border-radius: 999px;
  background: var(--line);
  cursor: pointer;
  overflow: hidden;
}
.voice-bar__fill {
  position: absolute;
  inset: 0 auto 0 0;
  background: var(--accent);
  border-radius: 999px;
  transition: width 0.15s linear;
}
.voice-time {
  font-size: 10px;
  color: var(--text-3);
  white-space: nowrap;
}
.typing-dots {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 34px;
  height: 20px;
}
.typing-dots i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--paper-ink);
  opacity: 0.15;
  animation: typing-dot 1.2s infinite;
}
.typing-dots i:nth-child(2) { animation-delay: 0.18s; }
.typing-dots i:nth-child(3) { animation-delay: 0.36s; }
@keyframes typing-dot {
  0%, 60%, 100% { opacity: 0.15; transform: translateY(0); }
  30% { opacity: 0.95; transform: translateY(-2px); }
}
.speak-err {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--bad);
}
</style>
