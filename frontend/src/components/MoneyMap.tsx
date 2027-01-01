// The money map: one column for each bank, in the order the money reached them. Cash comes last.
import type { MapEdge, MapNode } from '../types'
import { clock, taka } from '../ui'

const WIDE = 176, HIGH = 66, GAP_Y = 44, TOP = 34

type Place = { node: MapNode; x: number; y: number; column: number }

function look(node: MapNode): { edge: string; fill: string; words: string } {
  if (node.kind === 'cash') return { edge: 'var(--color-lost)', fill: '#fbf1f0', words: `${taka(node.amount)} lost` }
  if (node.kind === 'unseen') return { edge: 'var(--color-hidden)', fill: '#f1f3f5', words: `${taka(node.amount)} beyond our view` }
  if (node.kind === 'victim') return { edge: 'var(--color-ink)', fill: '#ffffff', words: node.amount ? `${taka(node.amount)} came back` : 'Money left here' }
  if (node.frozen) return { edge: 'var(--color-safe)', fill: '#eef7f2', words: `${taka(node.frozen)} frozen` }
  if (node.temporary) return { edge: 'var(--color-gold)', fill: '#fdf7ec', words: `${taka(node.temporary)} frozen for now` }
  return { edge: 'var(--color-brand)', fill: '#ffffff', words: node.amount ? `${taka(node.amount)} still here` : 'Passed through' }
}

function arrange(nodes: MapNode[]): { places: Map<string, Place>; columns: string[]; gap: number } {
  const columns = [...new Set(nodes.filter((n) => n.kind !== 'cash').map((n) => n.bank_name))]
  if (nodes.some((n) => n.kind === 'cash')) columns.push('Cash')
  const gap = columns.length > 4 ? 92 : 128   // closer together, so that five columns still fit on the page
  const filled = new Map<string, number>()
  const places = new Map<string, Place>()
  for (const node of nodes) {
    const name = node.kind === 'cash' ? 'Cash' : node.bank_name
    const column = columns.indexOf(name), row = filled.get(name) ?? 0
    filled.set(name, row + 1)
    places.set(node.key, { node, column, x: column * (WIDE + gap), y: TOP + row * (HIGH + GAP_Y) })
  }
  return { places, columns, gap }
}

/** Several payments between the same two accounts become one arrow. */
function joined(edges: MapEdge[]) {
  const found = new Map<string, MapEdge & { count: number }>()
  for (const edge of edges) {
    const key = `${edge.from}>${edge.to}`, known = found.get(key)
    if (known) { known.amount += edge.amount; known.count += 1 } else found.set(key, { ...edge, count: 1 })
  }
  return [...found.values()]
}

export function MoneyMap({ nodes, edges }: { nodes: MapNode[]; edges: MapEdge[] }) {
  const { places, columns, gap } = arrange(nodes)
  const arrows = joined(edges)
  // A payment that skips a bank passes below the boxes in between. Behind them, it would look like a payment to them.
  const below = new Map<string, number>()
  for (const { ref, from, to } of arrows) {
    const [left, right] = [places.get(from)!.column, places.get(to)!.column].sort((a, b) => a - b)
    if (right - left < 2) continue
    const passed = [...places.values()].filter((p) => p.column >= left && p.column <= right).map((p) => p.y + HIGH)
    below.set(ref, Math.max(...passed) + 28 + below.size * 38)
  }
  const width = columns.length * WIDE + (columns.length - 1) * gap + 62
  const height = Math.max(...[...places.values()].map((p) => p.y + HIGH + 10), ...[...below.values()].map((y) => y + 24))
  return (
    <div className="overflow-x-auto p-4">
      <svg viewBox={`-2 0 ${width} ${height}`} style={{ width: '100%', maxWidth: width, minWidth: Math.min(width, 1180) }} role="img"
        aria-label={`The money moved through ${columns.join(', ')}`} className="text-[12px]">
        <defs>
          <marker id="tip" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 8 4 0 8z" fill="#7d8f9c" /></marker>
        </defs>
        {columns.map((name, i) => <text key={name} x={i * (WIDE + gap)} y={16} fill="var(--color-soft)" fontWeight={600}>{name}</text>)}
        {arrows.map((edge) => {
          const a = places.get(edge.from)!, b = places.get(edge.to)!
          const words = edge.amount.toLocaleString('en-US')
          const about = `${taka(edge.amount)} at ${clock(edge.at)}${edge.count > 1 ? `, ${edge.count} payments` : ''}`
          if (a.column === b.column && Math.abs(a.y - b.y) === HIGH + GAP_Y) {
            // Neighbours in one bank: a short straight arrow between the two boxes.
            const down = b.y > a.y, x = a.x + 28
            return (
              <g key={edge.ref}>
                <title>{about}</title>
                <path d={`M${x} ${down ? a.y + HIGH : a.y} V${down ? b.y - 1 : b.y + HIGH + 1}`} stroke="#9fb0bb" strokeWidth={1.6} markerEnd="url(#tip)" />
                <text x={x + 10} y={(a.y + b.y + HIGH) / 2 + 4} fontWeight={650} fill="var(--color-ink)">{words} <tspan fontSize={10.5} fontWeight={400} fill="var(--color-soft)">{clock(edge.at)}</tspan></text>
              </g>
            )
          }
          const low = below.get(edge.ref)
          const forward = b.column > a.column
          const x1 = a.x + WIDE, y1 = a.y + HIGH / 2 + (forward ? 0 : 8)
          const x2 = forward ? b.x : b.x + WIDE, y2 = b.y + HIGH / 2 - (forward ? 0 : 8)
          const bend = forward ? gap / 2 : 46
          const c1 = x1 + bend, c2 = forward ? x2 - bend : Math.max(x1, x2) + bend
          const out = a.x + WIDE * (forward ? 0.62 : 0.38), into = b.x + WIDE * (forward ? 0.38 : 0.62)
          const deep = low && (8 * low - a.y - b.y - 2 * HIGH) / 6      // where the curve must pull so that its middle is at `low`
          const path = low ? `M${out} ${a.y + HIGH} C${out} ${deep} ${into} ${deep} ${into} ${b.y + HIGH + 1}` : `M${x1} ${y1} C${c1} ${y1} ${c2} ${y2} ${x2} ${y2}`
          const middleX = low ? (out + into) / 2 : (x1 + 3 * c1 + 3 * c2 + x2) / 8, middleY = low ?? (y1 + y2) / 2
          return (
            <g key={edge.ref}>
              <title>{about}</title>
              <path d={path} fill="none" stroke="#9fb0bb" strokeWidth={1.6} markerEnd="url(#tip)" />
              <rect x={middleX - words.length * 3.6 - 5} y={middleY - 17} width={words.length * 7.2 + 10} height={31} rx={4} fill="#fff" opacity={0.94} />
              <text x={middleX} y={middleY - 4} textAnchor="middle" fontWeight={650} fill="var(--color-ink)">{words}</text>
              <text x={middleX} y={middleY + 10} textAnchor="middle" fontSize={10.5} fill="var(--color-soft)">{clock(edge.at)}</text>
            </g>
          )
        })}
        {[...places.values()].map(({ node, x, y }) => {
          const style = look(node)
          return (
            <g key={node.key}>
              <rect x={x} y={y} width={WIDE} height={HIGH} rx={8} fill={style.fill} stroke={style.edge} strokeWidth={1.8} strokeDasharray={node.kind === 'unseen' ? '5 4' : undefined} />
              <text x={x + 12} y={y + 27} fontSize={14} fontWeight={650} fill="var(--color-ink)">{node.label}</text>
              <text x={x + 12} y={y + 47} fill={style.edge} fontWeight={600}>{style.words}</text>
            </g>
          )
        })}
      </svg>
    </div>
  )
}
