import { ref } from 'vue'

export const swUpdateAvailable = ref(false)

let registered = false

export function resetSwStateForTest() {
  registered = false
  swUpdateAvailable.value = false
}

export function registerServiceWorker(force = false) {
  if (registered) return
  if (!force && !import.meta.env.PROD) return
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return
  if (!('serviceWorker' in navigator)) return

  registered = true
  navigator.serviceWorker.addEventListener('message', (event) => {
    const data = event.data as { type?: string } | null
    if (data?.type === 'APP_SHELL_UPDATED') {
      swUpdateAvailable.value = true
    }
  })

  const doRegister = () => {
    navigator.serviceWorker.register('/sw.js', { scope: '/', updateViaCache: 'none' }).catch(() => {
      // 本地非安全上下文或浏览器禁用了 Service Worker 时静默降级
    })
  }

  if (document.readyState === 'complete') {
    doRegister()
  } else {
    window.addEventListener('load', doRegister, { once: true })
  }
}

export function dismissAppUpdate() {
  swUpdateAvailable.value = false
}

export function applyAppUpdate() {
  swUpdateAvailable.value = false
  window.location.reload()
}
