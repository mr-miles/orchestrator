import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { afterEach } from 'bun:test'
import { resetSchemaCache } from '../components/drafts/schema-cache'

GlobalRegistrator.register()

// React Testing Library: state updates are wrapped in act()
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// the drafts panel caches each document's schema for the page's life: a test's fake server
// mustn't hand its schemas to the next test
afterEach(resetSchemaCache)
