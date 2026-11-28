let current = null
const stopListeners = new Set()

/** 播放语音：同一时间只允许一条，开始新语音前会通知其他气泡停止状态 */
export function playSpeech(url, onEnd) {
  for (const listener of stopListeners) listener()
  if (current) {
    current.pause()
    current.src = ''
    current = null
  }
  const audio = new Audio(url)
  current = audio
  const done = () => {
    if (current === audio) current = null
    onEnd?.()
  }
  audio.onended = done
  audio.onerror = done
  audio.play().catch(done)
  return audio
}

export function stopSpeech() {
  if (current) {
    current.pause()
    current.src = ''
    current = null
  }
}

export function onSpeechStop(listener) {
  stopListeners.add(listener)
  return () => stopListeners.delete(listener)
}
