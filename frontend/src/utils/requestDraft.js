import { normalizeAssertions, stripLegacyAssertionValue } from './assertions.js'

// `none` is the backend default (no body at all); the editor must round-trip it.
export const BODY_TYPES = ['none', 'json', 'raw', 'form-data', 'x-www-form-urlencoded', 'binary']
export const REQUEST_FIELDS = [
  'method', 'url', 'request_type', 'headers', 'params', 'path_params', 'body', 'auth',
  'pre_request_script', 'post_request_script', 'assertions', 'extractors', 'settings'
]

// Clone JSON configuration without sharing nested objects with the owning page.
export function cloneDraft(value) {
  if (Array.isArray(value)) return value.map(cloneDraft)
  if (value && typeof value === 'object') {
    if (typeof Blob !== 'undefined' && value instanceof Blob) return value
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, cloneDraft(item)]))
  }
  return value
}

export function canonicalRows(rows = []) {
  if (!Array.isArray(rows)) throw new Error('apiTesting.requestEditor.rowsInvalid')
  return rows.map(row => ({
    key: row.key ?? '', value: row.value === undefined ? '' : cloneDraft(row.value), enabled: row.enabled !== false,
    type: row.type || 'text', description: row.description ?? ''
  }))
}

// The editor keeps the Postman-style `addTo` label; the API contract uses `in`.
function toAuthDraft(auth) {
  if (!auth || typeof auth !== 'object') return { type: 'none' }
  const draft = { ...auth }
  if (draft.type === 'api_key') {
    draft.addTo = draft.in || draft.addTo || 'header'
    delete draft.in
  }
  return draft
}

function toAuthPayload(auth) {
  if (!auth || typeof auth !== 'object') return { type: 'none' }
  const payload = { ...auth }
  if (payload.type === 'api_key') {
    payload.in = payload.addTo || payload.in || 'header'
    delete payload.addTo
  }
  return payload
}

export function createRequestDraft(source = {}) {
  return {
    method: source.method || 'GET', url: source.url || '', request_type: source.request_type || 'HTTP',
    headers: canonicalRows(source.headers ?? []), params: canonicalRows(source.params ?? []),
    path_params: canonicalRows(source.path_params ?? []),
    body: cloneDraft(source.body?.type ? source.body : { type: 'raw', data: '' }),
    auth: toAuthDraft(source.auth),
    // Scenario steps store scripts in the DTO's `scripts` object; ApiRequest
    // rows expose the same content as the two legacy columns.
    pre_request_script: source.pre_request_script || source.scripts?.pre_request || '',
    post_request_script: source.post_request_script || source.scripts?.post_request || '',
    assertions: cloneDraft(normalizeAssertions(source.assertions)), extractors: cloneDraft(source.extractors || []),
    settings: cloneDraft(source.settings || {})
  }
}

export async function serializeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192))
  }
  return { filename: file.name || 'binary', content_base64: btoa(binary), content_type: file.type || 'application/octet-stream' }
}

function validateFile(value) {
  if (!value || typeof value !== 'object' || typeof value.filename !== 'string' ||
      typeof value.content_base64 !== 'string' || typeof value.content_type !== 'string') {
    throw new Error('apiTesting.requestEditor.fileRequired')
  }
}

export async function serializeRequestDraft(source) {
  const draft = createRequestDraft(source)
  if (!BODY_TYPES.includes(draft.body.type)) throw new Error('apiTesting.requestEditor.bodyUnsupported')
  if (draft.body.type === 'json' && typeof draft.body.data === 'string') {
    try { draft.body.data = JSON.parse(draft.body.data) }
    catch { throw new Error('apiTesting.requestEditor.jsonInvalid') }
  }
  if (['form-data', 'x-www-form-urlencoded'].includes(draft.body.type)) {
    draft.body.data = canonicalRows(draft.body.data)
    for (const row of draft.body.data) {
      if (row.type === 'file') {
        if (draft.body.type !== 'form-data') throw new Error('apiTesting.requestEditor.urlencodedFile')
        if (typeof Blob !== 'undefined' && row.value instanceof Blob) row.value = await serializeFile(row.value)
        // Disabled file rows remain serializable too; paths must never reach the API.
        validateFile(row.value)
      }
    }
  }
  if (draft.body.type === 'binary' && draft.body.data != null && draft.body.data !== '') {
    if (typeof Blob !== 'undefined' && draft.body.data instanceof Blob) draft.body.data = await serializeFile(draft.body.data)
    validateFile(draft.body.data)
  }
  draft.assertions = draft.assertions.map(stripLegacyAssertionValue)
  draft.auth = toAuthPayload(draft.auth)
  return draft
}

export function validateBaseUrl(value, allowEmpty = false) {
  if (!value) return allowEmpty
  if (typeof value !== 'string') return false
  // Whitespace/control characters and backslashes never belong in an address.
  if (/[\s\x00-\x1f\x7f-\x9f\\]/.test(value)) return false
  if (/[?#]/.test(value)) return false
  if (value.includes('{') || value.includes('}')) return false
  // Check the raw text too: the URL constructor would silently resolve a
  // traversal segment and hide it from the path check below.
  let raw = value
  for (let pass = 0; pass < 5; pass += 1) {
    let decoded
    try {
      decoded = decodeURIComponent(raw)
    } catch {
      return false
    }
    if (decoded === raw) break
    raw = decoded
  }
  if (raw.split('/').includes('..') || raw.includes('{') || raw.includes('}')) return false
  let url
  try {
    url = new URL(value)
  } catch {
    return false
  }
  if (!['http:', 'https:'].includes(url.protocol) || !url.hostname) return false
  if (url.username || url.password || url.search || url.hash) return false
  if (url.port) {
    const port = Number(url.port)
    if (!Number.isInteger(port) || port < 1 || port > 65535) return false
  }
  if (!isValidHost(url.hostname)) return false
  if ((url.pathname || '').split('/').includes('..')) return false
  return true
}

const IPV4_RE = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/
// Mirrors the backend's host rule: bracketed IPv6, ``localhost``, IPv4, or a
// dotted domain whose labels are alphanumeric-with-dashes and whose TLD is at
// least two characters. Single-label and underscored hosts are rejected.
function isValidHost(host) {
  if (!host) return false
  if (host.startsWith('[')) return true
  if (host.toLowerCase() === 'localhost') return true
  if (IPV4_RE.test(host)) return true
  const labels = host.replace(/\.$/, '').split('.')
  if (labels.length < 2) return false
  const labelRe = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i
  if (!labels.every(label => labelRe.test(label))) return false
  return /^[a-z]{2,63}$/i.test(labels[labels.length - 1]) ||
    /^xn--[a-z0-9]{1,59}$/i.test(labels[labels.length - 1])
}

// A leading ``{{name}}`` (bare, ``env.`` or ``vars.``-namespaced) optionally
// preceded by one slash is a base-URL prefix. Everything else stays a path.
const BASE_PREFIX_RE = /^(\/)?\{\{\s*((?:(?:env|vars)\.)?[A-Za-z0-9_.\-[\]]+)\s*\}\}/

export function splitBaseUrlPrefix(url) {
  const text = String(url ?? '')
  const match = BASE_PREFIX_RE.exec(text)
  if (!match) return { name: '', rest: text }
  return { name: match[2].replace(/^(?:env|vars)\./, ''), rest: text.slice(match[0].length) }
}

// Only configured base URL names are removed; ordinary path variables remain.
export function rewriteBaseUrlPrefix(url, name, environment) {
  const prefix = splitBaseUrlPrefix(url)
  const extra = extraBaseUrlMap(environment)
  const isPrefix = prefix.name === 'base_url' || Object.hasOwn(extra, prefix.name)
  const rest = isPrefix ? prefix.rest : String(url ?? '')
  return name === 'base_url' || !name ? rest : `{{${name}}}${rest}`
}

// Extra base URLs are stored as ``[{name, url}]``; expose a name->url map.
export function extraBaseUrlMap(environment) {
  const entries = environment?.extra_base_urls
  if (!Array.isArray(entries)) return {}
  return Object.fromEntries(entries
    .filter(entry => entry && entry.name && entry.url)
    .map(entry => [entry.name, entry.url]))
}

// Which base URL a draft would use, given the environment and path prefix. A
// leading name that the environment does not define is an ordinary variable, so
// the default base URL stays in effect.
export function effectiveBaseUrl(draft, environment) {
  const { name } = splitBaseUrlPrefix(draft?.url)
  if (name && name !== 'base_url') {
    const extra = extraBaseUrlMap(environment)
    if (Object.hasOwn(extra, name)) return extra[name]
  }
  return environment?.base_url || ''
}

// This is a display-only estimate. The backend owns variable resolution and final addressing.
export function previewRequestUrl(draft, environment) {
  const { name, rest } = splitBaseUrlPrefix(draft?.url)
  const extra = extraBaseUrlMap(environment)
  // Only a name the environment actually defines is a prefix. A leading name it
  // does not define is a variable whose value is unknown here, so no address can
  // be shown; names elsewhere in the path are left as written, as before.
  const isPrefix = Boolean(name) && (name === 'base_url' || Object.hasOwn(extra, name))
  if (name && !isPrefix) return ''
  const base = effectiveBaseUrl(draft, environment)
  if (!validateBaseUrl(base)) return ''
  let path = isPrefix ? rest : String(draft?.url ?? '')
  if (/^[a-z][\w+.-]*:/i.test(path) || path.startsWith('//') || /[?#]/.test(path)) return ''
  for (const row of draft.path_params || []) {
    if (row.enabled !== false && row.key) path = path.split(`{${row.key}}`).join(encodeURIComponent(String(row.value)))
  }
  try {
    if (path.split('/').some(part => ['.', '..'].includes(decodeURIComponent(part)))) return ''
  } catch {
    return ''
  }
  let cleanBase = String(base).replace(/\/+$/, '')
  if (draft.request_type === 'WEBSOCKET') cleanBase = cleanBase.replace(/^http/, 'ws')
  const query = new URLSearchParams()
  for (const row of draft.params || []) {
    if (row.enabled !== false && row.key) query.append(row.key, String(row.value))
  }
  return `${cleanBase}/${path.replace(/^\/+/, '')}${query.size ? `?${query}` : ''}`
}

export function curlModelToDraft(model) {
  const source = model.body
  const types = { formdata: 'form-data', urlencoded: 'x-www-form-urlencoded', none: 'raw' }
  const type = types[source.mode] || source.mode
  const data = source.mode === 'json' ? source.json : source.mode === 'formdata' ? source.formdata :
    source.mode === 'urlencoded' ? source.urlencoded : source.raw || ''
  const path = model.path.replace(/%7B/gi, '{').replace(/%7D/gi, '}')
  const names = [...new Set(Array.from(path.matchAll(/(?<!\{)\{([^{}]+)\}(?!\})/g), match => match[1]))]
  return createRequestDraft({
    method: model.method, url: path, request_type: 'HTTP', params: canonicalRows(model.query),
    path_params: names.map(key => ({ key, value: '', enabled: true, type: 'text', description: '' })),
    headers: canonicalRows(model.headers), body: { type, data }, auth: model.auth || { type: 'none' },
    settings: { timeout: (model.timeout || 30000) / 1000 }
  })
}

export function toCodegenModel(draft, fullUrl) {
  const url = new URL(fullUrl)
  const type = draft.body.type
  const modes = { 'form-data': 'formdata', 'x-www-form-urlencoded': 'urlencoded' }
  return {
    method: draft.method, baseURL: url.origin, path: url.pathname,
    query: Array.from(url.searchParams, ([key, value]) => ({ key, value, enabled: true })),
    headers: canonicalRows(draft.headers), auth: cloneDraft(draft.auth),
    body: { mode: modes[type] || type, raw: type === 'raw' ? draft.body.data : '',
      json: typeof draft.body.data === 'string' ? draft.body.data : JSON.stringify(draft.body.data),
      formdata: type === 'form-data' ? canonicalRows(draft.body.data) : [],
      urlencoded: type === 'x-www-form-urlencoded' ? canonicalRows(draft.body.data) : [],
      binary: type === 'binary' ? draft.body.data : undefined },
    timeout: (draft.settings.timeout || 30) * 1000
  }
}

// Scenario steps keep the whole request in `config.request`, which follows the
// backend DTO: scripts live in a `scripts` object, not in the two legacy columns.
export async function serializeStepRequest(source) {
  const draft = await serializeRequestDraft(source)
  const { pre_request_script: pre, post_request_script: post, ...rest } = draft
  return { ...rest, scripts: { pre_request: pre || '', post_request: post || '' } }
}
