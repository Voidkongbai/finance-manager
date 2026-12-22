/* 账与本 · 轻量同源 PWA Service Worker（仅缓存公开 App Shell 与静态构建产物，严格绕过所有 /api/* 私有接口） */
const SHELL_CACHE = 'zhangben-shell-v2'
const MAX_STATIC_ENTRIES = 80
const PRECACHE_URLS = ['/', '/static/favicon.svg', '/static/site.webmanifest']

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) =>
        Promise.all(
          PRECACHE_URLS.map((url) =>
            fetch(url, { cache: 'no-cache' })
              .then((resp) => (resp.ok ? cache.put(url, resp) : undefined))
              .catch(() => undefined),
          ),
        ),
      )
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => {
        const stale = keys.filter((k) => k !== SHELL_CACHE)
        return Promise.all(stale.map((k) => caches.delete(k))).then(() => stale.length > 0)
      })
      .then(async (hadStale) => {
        await self.clients.claim()
        if (hadStale) await notifyShellUpdated()
      }),
  )
})

function isBypassPath(pathname) {
  return (
    pathname.startsWith('/api/') ||
    pathname === '/api' ||
    pathname === '/health' ||
    pathname === '/sw.js' ||
    pathname === '/docs' ||
    pathname === '/openapi.json' ||
    pathname.startsWith('/static/apidocs/')
  )
}

async function trimStaticCache(cache) {
  const keys = await cache.keys()
  if (keys.length <= MAX_STATIC_ENTRIES) return
  const removable = keys.filter((req) => {
    const u = new URL(req.url)
    return u.pathname.startsWith('/static/assets/')
  })
  const excess = keys.length - MAX_STATIC_ENTRIES
  for (let i = 0; i < Math.min(excess, removable.length); i++) {
    await cache.delete(removable[i])
  }
}

async function notifyShellUpdated() {
  const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
  for (const client of clients) {
    client.postMessage({ type: 'APP_SHELL_UPDATED' })
  }
}

async function handleNavigation(request) {
  const cache = await caches.open(SHELL_CACHE)
  const cached = await cache.match('/')
  // 必须在把 cached 交给 event.respondWith 消费其 body 之前同步 clone，否则后续对比会抛 TypeError
  const cachedForCompare = cached ? cached.clone() : null

  const networkUpdate = fetch('/', { cache: 'no-cache', credentials: 'same-origin' })
    .then(async (fresh) => {
      if (!fresh || !fresh.ok) return fresh
      const ct = fresh.headers.get('content-type') || ''
      if (!ct.includes('text/html')) return fresh
      const freshForCache = fresh.clone()
      const freshForCompare = fresh.clone()
      await cache.put('/', freshForCache)
      if (cachedForCompare) {
        const [oldText, newText] = await Promise.all([
          cachedForCompare.text().catch(() => ''),
          freshForCompare.text().catch(() => ''),
        ])
        if (oldText && newText && oldText !== newText) {
          await notifyShellUpdated()
        }
      }
      return fresh
    })
    .catch(() => null)

  if (cached) {
    // 已有本地外壳缓存：0ms 立即返回，后台静默检测新版本
    return { response: cached, waitUntil: networkUpdate }
  }
  const fresh = await networkUpdate
  if (fresh) return { response: fresh, waitUntil: null }
  return {
    response: new Response('当前离线且尚未缓存页面外壳，请恢复网络后重试。', {
      status: 503,
      headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    }),
    waitUntil: null,
  }
}

async function handleHashedAsset(request) {
  const cache = await caches.open(SHELL_CACHE)
  const cached = await cache.match(request)
  if (cached) return cached
  const fresh = await fetch(request)
  if (fresh && fresh.ok && fresh.type === 'basic') {
    await cache.put(request, fresh.clone())
    await trimStaticCache(cache)
  }
  return fresh
}

async function handlePublicStatic(request) {
  const cache = await caches.open(SHELL_CACHE)
  const cached = await cache.match(request)
  const networkPromise = fetch(request)
    .then(async (fresh) => {
      if (fresh && fresh.ok && fresh.type === 'basic') {
        await cache.put(request, fresh.clone())
      }
      return fresh
    })
    .catch(() => null)

  if (cached) return { response: cached, waitUntil: networkPromise }
  const fresh = await networkPromise
  if (fresh) return { response: fresh, waitUntil: null }
  return { response: new Response('', { status: 504 }), waitUntil: null }
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return

  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  if (isBypassPath(url.pathname)) return

  if (url.pathname === '/' || (request.mode === 'navigate' && !url.pathname.startsWith('/static/'))) {
    event.respondWith(
      handleNavigation(request).then(({ response, waitUntil }) => {
        if (waitUntil) event.waitUntil(waitUntil)
        return response
      }),
    )
    return
  }

  if (url.pathname.startsWith('/static/assets/')) {
    event.respondWith(handleHashedAsset(request))
    return
  }

  if (url.pathname.startsWith('/static/') || url.pathname === '/favicon.ico') {
    event.respondWith(
      handlePublicStatic(request).then(({ response, waitUntil }) => {
        if (waitUntil) event.waitUntil(waitUntil)
        return response
      }),
    )
  }
})
