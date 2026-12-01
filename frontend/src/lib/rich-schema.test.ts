import { describe, expect, test } from 'bun:test'
import { Editor, type JSONContent } from '@tiptap/core'
import { restrictedExtensions } from './rich-schema'

const ALLOWED_NODES = new Set(['doc', 'paragraph', 'text'])
const ALLOWED_MARKS = new Set(['bold', 'italic', 'code', 'link'])

function walk(n: JSONContent, out: { nodes: Set<string>; marks: Set<string>; text: string[] }) {
  out.nodes.add(n.type ?? '?')
  for (const m of n.marks ?? []) out.marks.add(m.type)
  if (n.text) out.text.push(n.text)
  for (const c of n.content ?? []) walk(c, out)
  return out
}

/** What the editor holds after ``html`` is pasted into it. */
function paste(html: string, single = false) {
  const editor = new Editor({ extensions: restrictedExtensions({ single }), content: '' })
  editor.view.pasteHTML(html)
  const json = editor.getJSON()
  editor.destroy()
  return { json, seen: walk(json, { nodes: new Set(), marks: new Set(), text: [] }) }
}

describe('the restricted editor schema', () => {
  test('pasted headings, lists, tables, images and HTML become paragraphs and text', () => {
    const { json, seen } = paste(
      '<h1>Title</h1><ul><li>one</li><li><b>two</b></li></ul>' +
        '<table><tr><td>cell</td></tr></table><img src="x.png" alt="pic">' +
        '<p><u>under</u> <s>struck</s> <em>kept</em> <script>alert(1)</script></p>' +
        '<blockquote>quoted</blockquote><pre><code>block</code></pre>',
    )
    expect([...seen.nodes].every((n) => ALLOWED_NODES.has(n))).toBe(true)
    expect([...seen.marks].every((m) => ALLOWED_MARKS.has(m))).toBe(true)
    const text = seen.text.join(' ')
    for (const w of ['Title', 'one', 'two', 'cell', 'under', 'struck', 'kept', 'quoted', 'block'])
      expect(text).toContain(w)
    expect(text).not.toContain('alert')
    expect(seen.marks.has('bold') && seen.marks.has('italic')).toBe(true)
    expect(json.type).toBe('doc')
  })

  test('links only to the web or mail', () => {
    const ok = paste('<p><a href="https://example.com">site</a></p>').seen
    expect(ok.marks.has('link')).toBe(true)
    const bad = paste('<p><a href="javascript:alert(1)">bad</a></p>').seen
    expect(bad.marks.has('link')).toBe(false)
    expect(bad.text.join('')).toContain('bad')
  })

  test('a one-line editor holds one paragraph', () => {
    const { json, seen } = paste('<p>first</p><p>second</p><h2>third</h2>', true)
    expect(json.content?.length).toBe(1)
    expect(json.content?.[0]?.type).toBe('paragraph')
    expect(seen.text.join('')).toBe('first second third') // nothing pasted is lost
  })
})
