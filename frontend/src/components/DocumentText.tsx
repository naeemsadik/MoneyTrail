// A bank document as its author laid it out: headings, lists, tables and bold words. Nothing else is interpreted.
import type { ReactNode } from 'react'

function bold(line: string): ReactNode[] {
  return line.split('**').map((part, i) => (i % 2 ? <b key={i} className="font-semibold">{part}</b> : part))
}

function Table({ lines }: { lines: string[] }) {
  const rows = lines.filter((l) => !/^\|[\s:|-]+\|?$/.test(l)).map((l) => l.replace(/^\||\|$/g, '').split('|').map((c) => c.trim()))
  return (
    <div className="overflow-x-auto"><table className="text-left">
      <thead><tr>{rows[0].map((c, i) => <th key={i} className="border-b border-line py-1.5 pr-6 font-semibold">{bold(c)}</th>)}</tr></thead>
      <tbody>{rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className="border-b border-line/70 py-1.5 pr-6">{bold(c)}</td>)}</tr>)}</tbody>
    </table></div>
  )
}

export function DocumentText({ text }: { text: string }) {
  const blocks = text.split(/\n\s*\n/).map((b) => b.split('\n').filter((l) => l.trim()))
  return (
    <div className="space-y-3 text-sm leading-relaxed">
      {blocks.filter((lines) => lines.length).map((lines, i) => {
        if (lines[0].startsWith('|')) return <Table key={i} lines={lines} />
        return (
          <div key={i}>
            {lines.map((line, j) => {
              const heading = line.match(/^#+\s+(.*)/), item = line.match(/^(\s*)(-|\d+\.)\s+(.*)/)
              if (heading) return <h3 key={j} className="pt-1 text-base font-semibold">{bold(heading[1])}</h3>
              if (item) return <p key={j} className="grid grid-cols-[1.6rem_1fr]" style={{ marginLeft: item[1].length * 6 }}><span className="text-soft">{item[2] === '-' ? '•' : item[2]}</span><span>{bold(item[3])}</span></p>
              return <p key={j}>{bold(line)}</p>
            })}
          </div>
        )
      })}
    </div>
  )
}
