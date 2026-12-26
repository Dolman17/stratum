import { TableKit } from "@tiptap/extension-table";
import { EditorContent, useEditor, useEditorState } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Bold, Heading1, Heading2, Italic, List, ListOrdered, Quote, Redo2, Strikethrough, Table, Underline, Undo2, type LucideIcon } from "lucide-react";

/** The document editor. It allows only the formatting that Word and PDF export can reproduce. */
export function RichText({ value, onChange, label, readOnly, page }: { value: object; onChange: (v: object) => void; label: string; readOnly?: boolean; page?: boolean }) {
  const editor = useEditor({
    extensions: [StarterKit.configure({ codeBlock: false, heading: { levels: [1, 2, 3] }, link: { openOnClick: false, protocols: ["https", "http", "mailto"] } }), TableKit.configure({ table: { resizable: false } })],
    content: value, editable: !readOnly, onUpdate: ({ editor: e }) => onChange(e.getJSON()),
    editorProps: { attributes: { class: `prose outline-none ${page ? "min-h-[60vh]" : "min-h-48"}`, role: "textbox", "aria-label": label, "aria-multiline": "true" } },
  });
  const on = useEditorState({ editor, selector: ({ editor: e }) => ({ bold: e?.isActive("bold"), italic: e?.isActive("italic"), underline: e?.isActive("underline"), strike: e?.isActive("strike"), h1: e?.isActive("heading", { level: 1 }), h2: e?.isActive("heading", { level: 2 }), ul: e?.isActive("bulletList"), ol: e?.isActive("orderedList"), quote: e?.isActive("blockquote"), canQuote: e?.can().toggleBlockquote(), table: e?.isActive("table"), undo: e?.can().undo(), redo: e?.can().redo() }) });
  if (!editor) return null;
  const c = () => editor.chain().focus();
  const tools: [string, LucideIcon, boolean | undefined, () => void, boolean?][] = [
    ["Bold", Bold, on?.bold, () => c().toggleBold().run()], ["Italic", Italic, on?.italic, () => c().toggleItalic().run()], ["Underline", Underline, on?.underline, () => c().toggleUnderline().run()], ["Strikethrough", Strikethrough, on?.strike, () => c().toggleStrike().run()],
    ["Heading 1", Heading1, on?.h1, () => c().toggleHeading({ level: 1 }).run()], ["Heading 2", Heading2, on?.h2, () => c().toggleHeading({ level: 2 }).run()], ["Bulleted list", List, on?.ul, () => c().toggleBulletList().run()], ["Numbered list", ListOrdered, on?.ol, () => c().toggleOrderedList().run()], ["Quotation", Quote, on?.quote, () => c().toggleBlockquote().run(), !on?.canQuote],
    ["Insert table", Table, on?.table, () => c().insertTable({ rows: 3, cols: 2, withHeaderRow: true }).run()], ["Undo", Undo2, undefined, () => c().undo().run(), !on?.undo], ["Redo", Redo2, undefined, () => c().redo().run(), !on?.redo],
  ];
  return (
    <div>
      {!readOnly && <div role="toolbar" aria-label="Formatting" className="mb-3 flex flex-wrap gap-0.5 rounded border border-line bg-surface p-1">
        {tools.map(([name, Icon, active, run, off]) => <button key={name} type="button" className={`btn btn-icon ${active ? "!bg-[var(--select)] !text-ink" : ""}`} aria-label={name} title={name === "Quotation" && off ? "Quotation (not available inside a list)" : name} aria-pressed={active} disabled={off} onClick={run}><Icon size={16} aria-hidden /></button>)}
        {on?.table && <><button type="button" className="btn btn-quiet" onClick={() => c().addRowAfter().run()}>Add row</button><button type="button" className="btn btn-quiet" onClick={() => c().addColumnAfter().run()}>Add column</button><button type="button" className="btn btn-quiet" onClick={() => c().deleteTable().run()}>Remove table</button></>}
      </div>}
      <div className={page ? "page mx-auto max-w-[794px] rounded-sm px-[8%] py-12 shadow-md" : "rounded border border-line p-4"}><EditorContent editor={editor} /></div>
    </div>
  );
}
