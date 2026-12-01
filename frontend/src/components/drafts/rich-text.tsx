import type { JSONContent } from '@tiptap/core'
import { EditorContent, useEditor, useEditorState } from '@tiptap/react'
import { BoldIcon, CodeIcon, ItalicIcon, LinkIcon } from 'lucide-react'
import { cn } from 'cn'
import { Button } from '@/components/ui/button'
import { restrictedExtensions, SAFE_LINK } from '@/lib/rich-schema'

/** A ProseMirror document of paragraphs (``prose``) or one paragraph's inline content (list
 * items, table cells). */
export type ProseDoc = { type: 'doc'; content: JSONContent[] }
export type Inline = JSONContent[]

/** A rich-text editor restricted to what the sections hold: paragraphs (or one line) with bold,
 * italic, inline code and links. ProseMirror's schema drops anything else, typed or pasted
 * (headings, lists, tables, images become plain paragraphs or text). */
export function RichText({
  value,
  onChange,
  single = false,
  onEnter,
  placeholder,
  label,
  autoFocus,
  className,
}: {
  value: ProseDoc | Inline
  onChange: (v: ProseDoc | Inline) => void
  single?: boolean
  onEnter?: () => void
  placeholder?: string
  label: string
  autoFocus?: boolean
  className?: string
}) {
  const doc: JSONContent = single
    ? {
        type: 'doc',
        content: [
          { type: 'paragraph', content: (value as Inline).length ? (value as Inline) : undefined },
        ],
      }
    : (value as ProseDoc)
  const editor = useEditor({
    extensions: restrictedExtensions({ single, placeholder, onEnter }),
    content: doc,
    autofocus: autoFocus ? 'end' : false,
    editorProps: {
      attributes: {
        'aria-label': label,
        role: 'textbox',
        'aria-multiline': single ? 'false' : 'true',
        class: cn(
          'min-h-8 w-full rounded-md border bg-background px-2 py-1 text-sm leading-relaxed outline-none focus-visible:ring-2 focus-visible:ring-ring/50',
          !single && 'min-h-24 space-y-2',
          '[&_a]:underline [&_code]:rounded [&_code]:bg-muted [&_code]:px-1',
          '[&_p.is-editor-empty:first-child::before]:pointer-events-none [&_p.is-editor-empty:first-child::before]:float-left [&_p.is-editor-empty:first-child::before]:h-0 [&_p.is-editor-empty:first-child::before]:text-muted-foreground [&_p.is-editor-empty:first-child::before]:content-[attr(data-placeholder)]',
        ),
      },
    },
    onUpdate: ({ editor: e }) => {
      const json = e.getJSON()
      onChange(single ? ((json.content?.[0]?.content ?? []) as Inline) : (json as ProseDoc))
    },
  })
  const active = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      bold: e?.isActive('bold') ?? false,
      italic: e?.isActive('italic') ?? false,
      code: e?.isActive('code') ?? false,
      link: e?.isActive('link') ?? false,
    }),
  })
  const setLink = () => {
    if (!editor) return
    if (editor.isActive('link')) {
      editor.chain().focus().unsetLink().run()
      return
    }
    const url = window.prompt('Link address (https://…)')?.trim()
    if (!url) return
    if (!SAFE_LINK.test(url)) {
      window.alert('Links start with http://, https:// or mailto:.')
      return
    }
    editor.chain().focus().setLink({ href: url }).run()
  }
  const tool = (on: boolean, name: string, icon: React.ReactNode, run: () => void) => (
    <Button
      type="button"
      variant={on ? 'secondary' : 'ghost'}
      size="icon-xs"
      aria-label={name}
      aria-pressed={on}
      title={name}
      onMouseDown={(e) => e.preventDefault()}
      onClick={run}
    >
      {icon}
    </Button>
  )
  return (
    <div className={cn('group/rt flex items-start gap-1', !single && 'flex-col', className)}>
      <div
        className={cn(
          'flex gap-0.5',
          single && 'order-2 opacity-0 group-focus-within/rt:opacity-100',
        )}
      >
        {tool(!!active?.bold, 'Bold', <BoldIcon />, () =>
          editor?.chain().focus().toggleBold().run(),
        )}
        {tool(!!active?.italic, 'Italic', <ItalicIcon />, () =>
          editor?.chain().focus().toggleItalic().run(),
        )}
        {tool(!!active?.code, 'Code', <CodeIcon />, () =>
          editor?.chain().focus().toggleCode().run(),
        )}
        {tool(!!active?.link, active?.link ? 'Remove link' : 'Link', <LinkIcon />, setLink)}
      </div>
      <EditorContent editor={editor} className="w-full min-w-0 flex-1" />
    </div>
  )
}
