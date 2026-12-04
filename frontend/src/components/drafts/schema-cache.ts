import type { Rules } from '@/lib/drafts-view'
import type { useDrafts } from './context'

// each document's schema, fetched once per server (a schema is fixed for its lifetime)
const schemaCache = new Map<string, Promise<Rules>>()

export function getSchema(api: ReturnType<typeof useDrafts>['api'], doc: string): Promise<Rules> {
  const key = `${api.base}:${doc.startsWith('specs/') ? 'specs/' : doc}`
  let p = schemaCache.get(key)
  if (!p) {
    p = api.schemaOf(doc).then((r) => r.rules as Rules)
    schemaCache.set(key, p)
    p.catch(() => schemaCache.delete(key))
  }
  return p
}

/** Tests: each starts with no cached schemas, so one fake server's can't reach the next. */
export function resetSchemaCache(): void {
  schemaCache.clear()
}
