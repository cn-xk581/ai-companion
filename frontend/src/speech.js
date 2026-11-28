let current = null
const stopListeners = new Set()

/** 播放语音：同一时间只允许一条；onProgress(currentTime, duration) 用于进度条 */
export function playSpeech(url, { onEnd, onProgress } = {}) {
  for (const listener of stopListeners) listener()
  if (current) {
    current.pause()
    current.src = ''
    current = null
  }
  const audio = new Audio(url)
  current = audio

  const report = () => onProgress?.(audio.currentTime || 0, audio.duration || 0)
  audio.ontimeupdate = report
  audio.onloadedmetadata = report
  audio.ondurationchange = report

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
