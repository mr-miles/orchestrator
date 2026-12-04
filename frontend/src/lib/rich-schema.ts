/** The editors' ProseMirror schema: exactly what the section formats hold (docs/drafting-workspace
 * 09 § Editors, 12). Paragraphs (or one line) of text with bold, italic, inline code and links
 * to http(s) or mailto. Anything else – headings, lists, tables, images, HTML – has no node or
 * mark here, so ProseMirror drops it when it is typed or pasted (its text is kept). */
import { Extension, type AnyExtension } from '@tiptap/core'
import { Fragment, Slice, type Node as PMNode } from '@tiptap/pm/model'
import { Plugin } from '@tiptap/pm/state'
import Bold from '@tiptap/extension-bold'
import Code from '@tiptap/extension-code'
import Document from '@tiptap/extension-document'
import Italic from '@tiptap/extension-italic'
import Link from '@tiptap/extension-link'
import Paragraph from '@tiptap/extension-paragraph'
import Text from '@tiptap/extension-text'
import { Placeholder, UndoRedo } from '@tiptap/extensions'

export const SAFE_LINK = /^(https?:\/\/|mailto:)/i

/** A pasted slice as one line: the inline content of every block, joined by spaces (a
 * one-line editor would otherwise drop all but the first paragraph). */
function oneLine(slice: Slice): Slice {
  const blocks: PMNode[] = []
  slice.content.descendants((n) => {
    if (n.isTextblock) {
      blocks.push(n)
      return false
    }
    return true
  })
  if (blocks.length <= 1) return slice
  const schema = blocks[0]!.type.schema
  const inline: PMNode[] = []
  blocks.forEach((b, i) => {
    if (i > 0) inline.push(schema.text(' '))
    b.content.forEach((c) => inline.push(c))
  })
  const para = schema.nodes.paragraph!.create(null, Fragment.from(inline))
  return new Slice(Fragment.from(para), 1, 1)
}

/** One paragraph only: Enter is the caller's (a new list item), not a new paragraph. */
const OneLine = (onEnter?: () => void) =>
  Extension.create({
    name: 'oneLine',
    addProseMirrorPlugins() {
      return [new Plugin({ props: { transformPasted: oneLine } })]
    },
    addKeyboardShortcuts() {
      return {
        Enter: () => {
          onEnter?.()
          return true
        },
        'Shift-Enter': () => true,
      }
    },
  })

export function restrictedExtensions({
  single = false,
  placeholder,
  onEnter,
}: { single?: boolean; placeholder?: string; onEnter?: () => void } = {}): AnyExtension[] {
  return [
    single ? Document.extend({ content: 'paragraph' }) : Document,
    Paragraph,
    Text,
    Bold,
    Italic,
    Code,
    Link.configure({
      openOnClick: false,
      autolink: false,
      linkOnPaste: true,
      protocols: ['http', 'https', 'mailto'],
      isAllowedUri: (url) => SAFE_LINK.test(url),
    }),
    UndoRedo,
    Placeholder.configure({ placeholder: placeholder ?? '' }),
    ...(single ? [OneLine(onEnter)] : []),
  ]
}
