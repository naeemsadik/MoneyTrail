// The live 3D city. It only shows things: nothing here waits for a click, and nothing flashes.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import * as THREE from 'three'
import { BANKS, type CityEvent, type Concern } from '../cityEvents'
import type { Bank } from '../types'
import type { Tone } from '../ui'

const INK = 0x0c2233, GREY = 0x46596a
const TONE: Record<Tone, number> = { safe: 0x4cc38a, lost: 0xf0736a, gold: 0xf2b84b, brand: 0x4fc4cb, plain: 0x9fb4c2 }
const SITES: Record<string, { x: number; z: number; colour: number }> = {
  BCB: { x: 0, z: -7.5, colour: 0x7fa6c4 }, SKY: { x: -13, z: -3.5, colour: 0x6f93c9 }, NEON: { x: 13, z: -3.5, colour: 0x6fb8bd },
  DOEL: { x: -6.2, z: 5.6, colour: 0x8aa0cf }, OHB: { x: 6.2, z: 5.6, colour: 0xa9a3a0 }, CASH: { x: 0, z: 10, colour: 0xb3322e },
}
const MAX_WAITING = 20, FRAME = 1 / 30

type Building = {
  group: THREE.Group; walls: THREE.MeshStandardMaterial[]; glow: THREE.MeshStandardMaterial[]; ring: THREE.MeshBasicMaterial
  label: HTMLDivElement; state: HTMLSpanElement; height: number; scale: number; colour: THREE.Color; lit: boolean; concerns: number
}
type Trip = { age: number; curve: THREE.QuadraticBezierCurve3; coin: THREE.Mesh; trail: THREE.Mesh<THREE.TubeGeometry, THREE.MeshBasicMaterial>; label: HTMLDivElement }
type Ripple = { age: number; mesh: THREE.Mesh<THREE.RingGeometry, THREE.MeshBasicMaterial> }

function windows(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas')
  canvas.width = 64; canvas.height = 128
  const pen = canvas.getContext('2d')!
  pen.fillStyle = '#000'; pen.fillRect(0, 0, 64, 128)
  for (let row = 0; row < 10; row++) for (let col = 0; col < 5; col++) {
    pen.fillStyle = (row * 7 + col * 5) % 4 ? '#ffd89a' : '#4a3d2a'
    pen.fillRect(5 + col * 12, 6 + row * 12, 6, 7)
  }
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  return texture
}

function textBox(parent: HTMLElement, look: string) {
  const box = document.createElement('div')
  box.className = `pointer-events-none absolute top-0 left-0 whitespace-nowrap will-change-transform ${look}`
  parent.append(box)
  return box
}

class City {
  private scene = new THREE.Scene()
  private camera = new THREE.PerspectiveCamera(36, 1, 0.1, 200)
  private renderer: THREE.WebGLRenderer
  private buildings = new Map<string, Building>()
  private roads: { mesh: THREE.Mesh<THREE.BoxGeometry, THREE.MeshBasicMaterial>; a: string; b: string }[] = []
  private trips: Trip[] = []
  private ripples: Ripple[] = []
  private money: CityEvent[] = []
  private checks: CityEvent[] = []
  private drone = new THREE.Group()
  private beam!: THREE.Mesh<THREE.ConeGeometry, THREE.MeshBasicMaterial>
  private scan: { event: CityEvent; age: number } | null = null
  private sinceTrip = 9
  private time = 0
  private last = 0
  private frame = 0
  private distance = 34
  private windowTexture = windows()
  private watcher: ResizeObserver
  private point = new THREE.Vector3()

  constructor(private box: HTMLElement, private still: boolean, private onShow: (event: CityEvent) => void) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'low-power' })
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5))
    this.renderer.domElement.className = 'block size-full'
    box.append(this.renderer.domElement)
    this.scene.background = new THREE.Color(INK)
    this.scene.add(new THREE.HemisphereLight(0xbcd8ec, 0x1a3448, 1.7))
    const sun = new THREE.DirectionalLight(0xffe3bd, 1.9)
    sun.position.set(-14, 16, 12)
    this.scene.add(sun)
    this.ground()
    for (const id of Object.keys(BANKS)) this.build(id)
    this.cashPoint()
    this.makeDrone()
    this.watcher = new ResizeObserver(() => this.resize())
    this.watcher.observe(box)
    this.resize()
    this.frame = requestAnimationFrame(this.tick)
  }

  private add<T extends THREE.Object3D>(thing: T, x: number, y: number, z: number, parent: THREE.Object3D = this.scene): T {
    thing.position.set(x, y, z)
    parent.add(thing)
    return thing
  }

  private ground() {
    const plate = this.add(new THREE.Mesh(new THREE.CircleGeometry(60, 64), new THREE.MeshBasicMaterial({ color: 0x12324a })), 0, 0, 0)
    plate.rotation.x = -Math.PI / 2
    // Ordinary houses around the banks. The same ones each time, and never on a road.
    const houses = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial({ color: 0x244a62, roughness: 0.9 }), 190)
    const place = new THREE.Matrix4()
    const random = (n: number) => { const x = Math.sin(n * 91.7) * 43758.5; return x - Math.floor(x) }
    for (let i = 0; i < 190; i++) {
      const angle = Math.PI * (0.86 + random(i) * 1.28), far = 19 + random(i + 500) * 20,   // none in front, where they would hide the banks
        tall = 0.5 + random(i + 900) * 1.9
      place.makeScale(0.9 + random(i + 200), tall, 0.9 + random(i + 300))
      place.setPosition(Math.cos(angle) * far, tall / 2, Math.sin(angle) * far * 0.85)
      houses.setMatrixAt(i, place)
    }
    this.scene.add(houses)
    const ids = Object.keys(BANKS)
    ids.forEach((a, i) => ids.slice(i + 1).forEach((b) => {
      const from = SITES[a], to = SITES[b], length = Math.hypot(to.x - from.x, to.z - from.z)
      const mesh = this.add(new THREE.Mesh(new THREE.BoxGeometry(length, 0.03, 0.2), new THREE.MeshBasicMaterial({ color: 0x4fc4cb, transparent: true, opacity: 0 })), (from.x + to.x) / 2, 0.03, (from.z + to.z) / 2)
      mesh.rotation.y = -Math.atan2(to.z - from.z, to.x - from.x)
      this.roads.push({ mesh, a, b })
    }))
  }

  private build(id: string) {
    const site = SITES[id], group = new THREE.Group(), walls: THREE.MeshStandardMaterial[] = [], glow: THREE.MeshStandardMaterial[] = []
    const wall = (lit: boolean) => {
      const made = new THREE.MeshStandardMaterial({ color: GREY, roughness: 0.65, emissive: 0xffffff, emissiveIntensity: 0, emissiveMap: lit ? this.windowTexture : null })
      walls.push(made); if (lit) glow.push(made)
      return made
    }
    const block = (w: number, h: number, d: number, x = 0, y = 0, z = 0, lit = true) => this.add(new THREE.Mesh(new THREE.BoxGeometry(w, h, d), wall(lit)), x, y + h / 2, z, group)
    const round = (r: number, h: number, y = 0, lit = true, top = r) => this.add(new THREE.Mesh(new THREE.CylinderGeometry(top, r, h, 28), wall(lit)), 0, y + h / 2, 0, group)
    let height = 4
    if (id === 'BCB') {         // the old city bank: steps, columns and a roof
      block(4.8, 0.4, 3.8, 0, 0, 0, false); block(3.8, 2.6, 2.8, 0, 0.4)
      for (let i = 0; i < 5; i++) this.add(new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.18, 2.6, 12), wall(false)), -1.8 + i * 0.9, 1.7, 1.7, group)
      block(4.5, 0.35, 3.7, 0, 3, 0, false); block(2.2, 2, 1.8, 0, 3.35)
      const roof = this.add(new THREE.Mesh(new THREE.ConeGeometry(1.8, 1, 4), wall(false)), 0, 5.85, 0, group)
      roof.rotation.y = Math.PI / 4
      height = 6.4
    } else if (id === 'SKY') {  // two towers and a bridge
      block(4.2, 0.5, 3, 0, 0, 0, false); block(1.6, 6.8, 1.9, -0.95, 0.5); block(1.6, 5.3, 1.9, 0.95, 0.5); block(0.7, 0.4, 1, 0, 4, 0, false)
      height = 7.3
    } else if (id === 'NEON') { // a stack that gets smaller
      block(3.6, 1.8, 3.2); block(2.8, 1.8, 2.5, 0.25, 1.8); block(1.9, 2, 1.8, -0.1, 3.6); block(0.12, 1.2, 0.12, -0.1, 5.6, 0, false)
      height = 6.8
    } else if (id === 'DOEL') { // a round tower
      round(2.1, 0.5, 0, false); round(1.65, 3.8, 0.5, true, 1.45); round(1.75, 0.3, 4.3, false); round(0.8, 0.5, 4.6, false, 0.2)
      height = 5.1
    } else {                    // a harbour house and its tower
      block(4.2, 1.9, 2.8); block(1.3, 4, 1.3, 1.3, 0, 0.3)
      const roof = this.add(new THREE.Mesh(new THREE.ConeGeometry(1.1, 1.1, 4), wall(false)), 1.3, 4.55, 0.3, group)
      roof.rotation.y = Math.PI / 4
      block(4.4, 0.25, 3, 0, 1.9, 0, false)
      height = 5.1
    }
    this.add(group, site.x, 0, site.z)
    const ring = new THREE.MeshBasicMaterial({ color: TONE.plain, transparent: true, opacity: 0.25, side: THREE.DoubleSide })
    this.add(new THREE.Mesh(new THREE.RingGeometry(3, 3.16, 64), ring), site.x, 0.05, site.z).rotation.x = -Math.PI / 2
    const label = textBox(this.box, 'rounded-md bg-ink/75 px-2 py-1 text-center text-xs text-white')
    const name = document.createElement('b')
    name.className = 'block font-semibold'; name.textContent = BANKS[id]
    const state = document.createElement('span')
    label.append(name, state)
    this.buildings.set(id, { group, walls, glow, ring, label, state, height, scale: 1, colour: new THREE.Color(site.colour), lit: false, concerns: 0 })
  }

  private cashPoint() {
    const { x, z } = SITES.CASH, red = new THREE.MeshStandardMaterial({ color: 0xb3322e, roughness: 0.6, emissive: 0xb3322e, emissiveIntensity: 0.35 })
    this.add(new THREE.Mesh(new THREE.BoxGeometry(1.2, 1.5, 0.8), red), x, 0.75, z)
    const screen = new THREE.MeshBasicMaterial({ color: 0xffd9d4 })
    this.add(new THREE.Mesh(new THREE.PlaneGeometry(0.7, 0.4), screen), x, 1.05, z + 0.41)
    const ring = new THREE.MeshBasicMaterial({ color: TONE.lost, transparent: true, opacity: 0.5, side: THREE.DoubleSide })
    this.add(new THREE.Mesh(new THREE.RingGeometry(1.35, 1.45, 48), ring), x, 0.05, z).rotation.x = -Math.PI / 2
    this.cashLabel = textBox(this.box, 'rounded-md bg-ink/75 px-2 py-1 text-xs font-semibold text-white')
    this.cashLabel.textContent = 'Cash'
  }
  private cashLabel!: HTMLDivElement

  private makeDrone() {
    const shell = new THREE.MeshStandardMaterial({ color: 0xe8f3f5, roughness: 0.35, emissive: 0x4fc4cb, emissiveIntensity: 0.25 })
    const body = new THREE.Mesh(new THREE.SphereGeometry(0.42, 20, 14), shell)
    body.scale.y = 0.55
    const halo = new THREE.Mesh(new THREE.TorusGeometry(0.72, 0.05, 8, 36), new THREE.MeshBasicMaterial({ color: 0x4fc4cb }))
    halo.rotation.x = Math.PI / 2
    const cone = new THREE.ConeGeometry(2.1, 1, 32, 1, true)
    cone.translate(0, -0.5, 0)
    this.beam = new THREE.Mesh(cone, new THREE.MeshBasicMaterial({ color: 0x4fc4cb, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false }))
    this.drone.add(body, halo, this.beam)
    this.add(this.drone, 0, 9, 0)
  }

  update(banks: Bank[], connected: Set<string>, concerns: Concern[]) {
    for (const [id, b] of this.buildings) {
      b.lit = connected.has(id)
      b.concerns = concerns.filter((c) => c.bank === id).length
      b.scale = 1 + Math.min(banks.find((k) => k.bank === id)?.cases ?? 0, 20) * 0.03
      const state = (b.lit ? 'Connected' : 'Not connected') + (b.concerns ? ` · ${b.concerns} to note` : '')
      if (b.state.textContent !== state) b.state.textContent = state
      b.state.className = b.concerns ? 'text-[#ffb3ac]' : b.lit ? 'text-[#9fe0e3]' : 'text-white/60'
    }
  }

  /** After a long pause only the newest are played. The lists beside the city miss nothing. */
  play(events: CityEvent[]) {
    this.money = [...this.money, ...events.filter((e) => e.kind === 'money')].slice(-MAX_WAITING)
    this.checks = [...this.checks, ...events.filter((e) => e.kind === 'check')].slice(-MAX_WAITING)
    for (const e of events.filter((e) => e.kind === 'action').slice(-5)) { this.ripple(e.bank, e.tone); this.onShow(e) }
  }

  private ripple(bank: string, tone: Tone) {
    const site = SITES[bank]
    if (!site) return
    const mesh = this.add(new THREE.Mesh(new THREE.RingGeometry(0.94, 1, 56), new THREE.MeshBasicMaterial({ color: TONE[tone], transparent: true, opacity: 0, side: THREE.DoubleSide })), site.x, 0.07, site.z)
    mesh.rotation.x = -Math.PI / 2
    this.ripples.push({ age: 0, mesh })
  }

  private startTrip(event: CityEvent) {
    const a = SITES[event.from!], b = SITES[event.to!], same = event.from === event.to
    const start = new THREE.Vector3(a.x - (same ? 1.6 : 0), 2, a.z + 1), end = new THREE.Vector3(b.x + (same ? 1.6 : 0), 1.6, b.z + 1)
    const middle = start.clone().lerp(end, 0.5).setY(5 + start.distanceTo(end) * 0.28)
    const curve = new THREE.QuadraticBezierCurve3(start, middle, end), colour = TONE[event.tone]
    const trail = new THREE.Mesh(new THREE.TubeGeometry(curve, 48, 0.07, 6), new THREE.MeshBasicMaterial({ color: colour, transparent: true, opacity: 0.75 }))
    const coin = new THREE.Mesh(new THREE.CylinderGeometry(0.55, 0.55, 0.14, 28), new THREE.MeshStandardMaterial({ color: colour, metalness: 0.35, roughness: 0.35, emissive: colour, emissiveIntensity: 0.45 }))
    coin.rotation.x = Math.PI / 2
    const label = textBox(this.box, 'rounded bg-white px-1.5 py-0.5 text-xs font-semibold text-ink')
    label.textContent = event.amount ?? ''
    this.scene.add(trail, coin)
    this.trips.push({ age: 0, curve, coin, trail, label })
    this.onShow(event)
  }

  private free(mesh: THREE.Mesh) {
    this.scene.remove(mesh)
    mesh.geometry.dispose();
    (mesh.material as THREE.Material).dispose()
  }

  private pin(label: HTMLDivElement, x: number, y: number, z: number) {
    this.point.set(x, y, z).project(this.camera)
    const wide = this.box.clientWidth, half = label.offsetWidth / 2
    const left = Math.min(Math.max((this.point.x + 1) / 2 * wide, half + 6), wide - half - 6)
    label.style.transform = `translate(${left.toFixed(1)}px, ${((1 - this.point.y) / 2 * this.box.clientHeight).toFixed(1)}px) translate(-50%, -100%)`
  }

  private resize() {
    const { clientWidth: w, clientHeight: h } = this.box
    if (!w || !h) return
    this.renderer.setSize(w, h, false)
    this.camera.aspect = w / h
    this.distance = Math.max(34, 54 / this.camera.aspect)
    this.scene.fog = new THREE.Fog(INK, this.distance + 4, this.distance + 44)   // behind the banks, however far the camera is
    this.camera.updateProjectionMatrix()
  }

  private tick = (now: number) => {
    this.frame = requestAnimationFrame(this.tick)
    const passed = (now - this.last) / 1000
    if (passed < FRAME * 0.9) return
    this.last = now
    const dt = Math.min(passed, 0.1)
    this.time += dt
    const turn = this.still ? 0 : Math.sin(this.time / 24) * 0.22
    this.camera.position.set(Math.sin(turn) * this.distance, this.distance * 0.56, Math.cos(turn) * this.distance)
    this.camera.lookAt(0, 2.9, 0)
    this.camera.updateMatrixWorld()
    const ease = this.still ? 1 : 1 - Math.exp(-dt * 2.2)
    this.moveBuildings(ease)
    this.moveMoney(dt)
    this.moveDrone(dt, ease)
    this.pin(this.cashLabel, SITES.CASH.x, 2.2, SITES.CASH.z)
    this.renderer.render(this.scene, this.camera)
  }

  private moveBuildings(ease: number) {
    const off = new THREE.Color(GREY)
    for (const [id, b] of this.buildings) {
      b.group.scale.y += (b.scale - b.group.scale.y) * ease
      for (const m of b.walls) m.color.lerp(b.lit ? b.colour : off, ease)
      for (const m of b.glow) m.emissiveIntensity += ((b.lit ? 0.95 : 0) - m.emissiveIntensity) * ease
      // A bank with open concerns has a red ring that breathes slowly, about once in six seconds.
      b.ring.color.set(b.concerns ? TONE.lost : b.lit ? TONE.brand : TONE.plain)
      b.ring.opacity = b.concerns ? 0.7 + (this.still ? 0 : Math.sin(this.time) * 0.2) : b.lit ? 0.55 : 0.2
      this.pin(b.label, SITES[id].x, b.height * b.group.scale.y + 0.5, SITES[id].z)
    }
    for (const { mesh, a, b } of this.roads) {
      const open = this.buildings.get(a)!.lit && this.buildings.get(b)!.lit
      mesh.material.opacity += ((open ? 0.42 : 0) - mesh.material.opacity) * ease
    }
  }

  private moveMoney(dt: number) {
    this.sinceTrip += dt
    if (this.money.length && this.sinceTrip > (this.money.length > 6 ? 0.5 : 1.3)) { this.startTrip(this.money.shift()!); this.sinceTrip = 0 }
    this.trips = this.trips.filter((trip) => {
      trip.age += dt
      const t = this.still ? 1 : Math.min(trip.age / 2.8, 1), eased = t * t * (3 - 2 * t)
      const fade = Math.max(0, 1 - Math.max(0, trip.age - 3.2) / 1.6)
      trip.curve.getPoint(eased, trip.coin.position)
      trip.coin.rotation.z = this.still ? 0 : trip.age * 2.4
      trip.trail.geometry.setDrawRange(0, Math.ceil(eased * 48) * 36)
      trip.trail.material.opacity = 0.75 * fade
      trip.coin.scale.setScalar(Math.max(fade, 0.001))
      trip.label.style.opacity = String(fade)
      this.pin(trip.label, trip.coin.position.x, trip.coin.position.y + 1, trip.coin.position.z)
      if (fade > 0) return true
      this.free(trip.trail); this.free(trip.coin); trip.label.remove()
      return false
    })
    this.ripples = this.ripples.filter((r) => {
      r.age += dt
      const t = r.age / 3
      r.mesh.scale.setScalar(this.still ? 3.4 : 2.6 + t * 1.6)
      r.mesh.material.opacity = Math.max(0, Math.sin(Math.min(t, 1) * Math.PI) * 0.8)
      if (t < 1) return true
      this.free(r.mesh)
      return false
    })
  }

  private moveDrone(dt: number, ease: number) {
    if (!this.scan && this.checks.length) {
      this.scan = { event: this.checks.shift()!, age: 0 }
      this.beam.material.color.set(TONE[this.scan.event.tone])
      this.onShow(this.scan.event)
    }
    const at = this.scan && this.buildings.get(this.scan.event.bank)
    const site = this.scan && SITES[this.scan.event.bank]
    const top = at ? at.height * at.group.scale.y : 0
    const goal = site && at ? this.point.set(site.x, top + 4, site.z)
      : this.point.set(this.still ? 0 : Math.sin(this.time / 7) * 4, 9.5, this.still ? 0 : Math.cos(this.time / 7) * 3)
    const arrived = this.drone.position.distanceTo(goal) < 1
    this.drone.position.lerp(goal, ease)
    this.beam.scale.set(1, this.drone.position.y, 1)
    const shining = this.scan && at && arrived
    this.beam.material.opacity += ((shining ? 0.2 : 0) - this.beam.material.opacity) * (1 - Math.exp(-dt * 4))
    if (!this.scan) return
    this.scan.age += dt
    if (this.scan.age > (this.checks.length > 4 ? 1.5 : 3.4)) {
      this.ripple(this.scan.event.bank, this.scan.event.tone)
      this.scan = null
    }
  }

  dispose() {
    cancelAnimationFrame(this.frame)
    this.watcher.disconnect()
    this.scene.traverse((thing) => {
      if (!(thing instanceof THREE.Mesh)) return
      thing.geometry.dispose()
      for (const m of [thing.material].flat() as THREE.Material[]) m.dispose()
    })
    this.windowTexture.dispose()
    this.renderer.dispose()
    this.box.replaceChildren()
  }
}

type Props = { banks: Bank[]; connected: string[]; concerns: Concern[]; events: CityEvent[] | null; onShow: (event: CityEvent) => void; fallback: ReactNode }

export default function BankCity({ banks, connected, concerns, events, onShow, fallback }: Props) {
  const box = useRef<HTMLDivElement>(null), city = useRef<City | null>(null), seen = useRef<number | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    try {
      city.current = new City(box.current!, matchMedia('(prefers-reduced-motion: reduce)').matches, onShow)
    } catch { setFailed(true) }
    return () => { city.current?.dispose(); city.current = null }
  }, [onShow])
  useEffect(() => { city.current?.update(banks, new Set(connected), concerns) })
  useEffect(() => {
    if (!events) return
    // What had happened before the page opened is not played again.
    if (seen.current !== null) city.current?.play(events.filter((e) => e.id > seen.current!))
    seen.current = Math.max(seen.current ?? 0, events.at(-1)?.id ?? 0)
  }, [events])
  return failed ? <>{fallback}</> : <div ref={box} role="img" aria-label="Live 3D view of the five banks. The same events are in the lists on this page." className="absolute inset-0 overflow-hidden" />
}
