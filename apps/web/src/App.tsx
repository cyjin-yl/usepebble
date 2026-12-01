import { createControlLabelRef } from '@proto.ui/core'
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Bluetooth, CircuitBoard, Cpu, Info, Keyboard, Monitor, MousePointer2, Play, Smartphone, Square, Unplug } from 'lucide-react'
import {
  ShadcnButton as Button, ShadcnSwitch as Switch,
  ShadcnTabsRoot, ShadcnTabsList, ShadcnTabsTrigger, ShadcnTabsContent,
  ShadcnSelectRoot, ShadcnSelectTrigger, ShadcnSelectValue, ShadcnSelectContent, ShadcnSelectSurface, ShadcnSelectViewport, ShadcnSelectItem, ShadcnSelectItemText,
  ShadcnDialogRoot, ShadcnDialogTrigger, ShadcnDialogContent, ShadcnDialogTitle, ShadcnDialogDescription, ShadcnDialogMask,
  ShadcnLabelRoot, ShadcnInputRoot, ShadcnTextareaRoot, ShadcnTooltipRoot, ShadcnTooltipTrigger, ShadcnTooltipContent,
} from '../proto-ui/components/react'
import { connectionLabel, demoChannels, demoDevices, demoOperator, effectMessage, request, targetName, timeLabel, type Channel, type Channels, type Devices, type Hid, type Method, type Operator, type Trace } from './model'
import { DeviceManager } from './Devices'

type Mode = 'checking' | 'bridge' | 'demo' | 'lost'
const rhea = { styleProfile: 'rhea' } as const
const explicitDemo = new URLSearchParams(location.search).get('demo') === '1'
const defaultTrace: Operator = { run: null, events: [], vlm: { available: false } }
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Bridge request failed.'
const targetHeader = (channel: Channel): Record<string, string> => channel.target_id ? { 'X-Pebble-Target': channel.target_id } : {}

function Appearance() {
  const [value, setValue] = useState(() => localStorage.getItem('pebble-appearance') ?? 'system')
  useEffect(() => {
    if (value === 'light' || value === 'dark') document.documentElement.dataset.theme = value
    else delete document.documentElement.dataset.theme
    localStorage.setItem('pebble-appearance', value)
  }, [value])
  return <ShadcnSelectRoot {...rhea} value={value} onValueChange={({ value }) => setValue(value)}>
    <ShadcnSelectTrigger {...rhea} size="sm" accessibleLabel="Appearance"><ShadcnSelectValue {...rhea} /></ShadcnSelectTrigger>
    <ShadcnSelectContent {...rhea} position="popper" align="end" sideOffset={6}>
      <ShadcnSelectSurface {...rhea}><ShadcnSelectViewport {...rhea}>
        {['system', 'light', 'dark'].map(item => <ShadcnSelectItem {...rhea} key={item} value={item} textValue={item[0].toUpperCase() + item.slice(1)}>
          <ShadcnSelectItemText {...rhea}>{item[0].toUpperCase() + item.slice(1)}</ShadcnSelectItemText>
        </ShadcnSelectItem>)}
      </ShadcnSelectViewport></ShadcnSelectSurface>
    </ShadcnSelectContent>
  </ShadcnSelectRoot>
}

function Recovery({ demo, available }: { demo: boolean; available: boolean }) {
  const [note, setNote] = useState('Live firmware telemetry is unavailable.')
  return <ShadcnDialogRoot {...rhea} onOpenChange={({ open }) => {
    if (open && available) void request<{ esp32_s3?: { detail?: string } }>('/api/recovery').then(value => setNote(value.esp32_s3?.detail ?? 'Live firmware telemetry is unavailable.')).catch(() => setNote('Could not read firmware metadata from the bridge.'))
  }}>
    <ShadcnDialogTrigger {...rhea} className="toolbar-button"><Cpu size={16} aria-hidden="true" /> Firmware &amp; recovery</ShadcnDialogTrigger>
    <ShadcnDialogMask {...rhea} />
    <ShadcnDialogContent {...rhea} className="recovery-dialog">
      <ShadcnDialogTitle {...rhea}>Firmware &amp; recovery</ShadcnDialogTitle>
      <ShadcnDialogDescription {...rhea}>{demo ? 'Sample slot states. No firmware operations run in demo mode.' : note}</ShadcnDialogDescription>
      <section><h3>ESP32-S3</h3>
        <dl className="recovery-values"><div><dt><code>factory_recovery</code></dt><dd>{demo ? 'Recovery image' : 'Not reported'}</dd></div>
          <div><dt><code>ota_0</code></dt><dd>{demo ? 'Running (sample)' : 'Not reported'}</dd></div>
          <div><dt><code>ota_1</code></dt><dd>{demo ? 'Standby (sample)' : 'Not reported'}</dd></div></dl>
        <p>Use the physical recovery gesture if both OTA slots fail to boot.</p>
      </section>
      <section><h3>CH582F</h3>
        <dl className="recovery-values"><div><dt>Flash boundary</dt><dd>One-way UART</dd></div><div><dt>App layout</dt><dd>Single slot</dd></div><div><dt>Protection state</dt><dd>Not reported</dd></div></dl>
        <p>The updater cannot report delivery or boot success. Verify the application independently; keep physical ROM rescue available.</p>
      </section>
    </ShadcnDialogContent>
  </ShadcnDialogRoot>
}

function useFrame(id: number | undefined, target: string | null | undefined, enabled: boolean) {
  const [frame, setFrame] = useState<{ id: number; target: string | null | undefined; url: string }>()
  useEffect(() => {
    if (!enabled || id === undefined || !target) return
    let socket: WebSocket | undefined
    let retry: ReturnType<typeof setTimeout> | undefined
    let objectURL: string | undefined
    let closed = false
    function connect() {
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws/frames/${encodeURIComponent(target!)}`)
      socket.binaryType = 'blob'
      socket.onmessage = ({ data }) => {
        if (closed || !(data instanceof Blob)) return
        const previous = objectURL
        objectURL = URL.createObjectURL(new Blob([data], { type: 'image/png' }))
        setFrame({ id: id!, target, url: objectURL })
        if (previous) URL.revokeObjectURL(previous)
      }
      socket.onclose = () => {
        if (closed) return
        setFrame(undefined)
        retry = setTimeout(connect, 2000)
      }
    }
    connect()
    return () => {
      closed = true
      socket?.close()
      if (retry) clearTimeout(retry)
      if (objectURL) URL.revokeObjectURL(objectURL)
    }
  }, [id, target, enabled])
  return enabled && frame && frame.id === id && frame.target === target ? frame.url : undefined
}

function SampleDesktop({ channel }: { channel: Channel }) {
  return <div className="sample-desktop" aria-label="Simulated desktop frame">
    <div className="sample-menubar"><span><strong>{targetName(channel)}</strong><span className="sample-menu">File &nbsp; Edit &nbsp; View</span></span><span>Mon 10:41</span></div>
    <div className="sample-window">
      <div className="sample-title"><span className="sample-window-dots" aria-hidden="true"><i /><i /><i /></span>Bench notes</div>
      <div className="sample-document"><h3>Receiver check</h3><p>This is a sample screen. Keyboard and pointer input stay in the demo.</p><ul><li>Frame transport: PNG</li><li>Input path: BLE HID</li></ul></div>
    </div>
  </div>
}

function renderKey(event: KeyboardEvent) {
  if (event.nativeEvent.isComposing || event.repeat || ['Escape', 'Tab', 'Meta', 'Control', 'Shift', 'Alt'].includes(event.key)) return
  const physical = /^Key[A-Z]$/.test(event.code) ? event.code.slice(3) : /^Digit[0-9]$/.test(event.code) ? event.code.slice(5) : null
  if (!physical && !/^(Enter|Backspace|Delete|Home|End|PageUp|PageDown|Arrow(Up|Down|Left|Right)|F([1-9]|1[012])| )$/.test(event.key)) return
  return [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift', event.metaKey && 'Meta', physical ?? (event.key === ' ' ? 'Space' : event.key)].filter(Boolean).join('+')
}

function TraceTable({ events }: { events: Trace[] }) {
  return <section className="trace" aria-labelledby="trace-title">
    <div className="section-heading"><h2 id="trace-title">Action trace</h2><span className="muted">{events.length} {events.length === 1 ? 'event' : 'events'}</span></div>
    <div className="table-scroll"><table><thead><tr><th scope="col">Time</th><th scope="col">Channel</th><th scope="col">Source</th><th scope="col">Action</th></tr></thead>
      <tbody>{events.length ? events.slice(-40).reverse().map(entry => <tr key={entry.id}>
        <td className="mono">{timeLabel(entry.at)}</td><td className="mono">{entry.channel_id ? `CH${entry.channel_id}` : '—'}</td><td>{entry.source}</td><td>{entry.message}</td>
      </tr>) : <tr><td colSpan={4} className="muted">No actions recorded.</td></tr>}</tbody>
    </table></div>
  </section>
}

export function App() {
  const [mode, setMode] = useState<Mode>(explicitDemo ? 'demo' : 'checking')
  const [data, setData] = useState<Channels>(() => explicitDemo ? demoChannels() : { mode: 'serial', active_channel: null, channels: [] })
  const [devices, setDevices] = useState<Devices | null>(() => explicitDemo ? demoDevices() : null)
  const [operator, setOperator] = useState(() => explicitDemo ? demoOperator() : defaultTrace)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const busy = useRef(false)
  const revision = useRef(0)
  const [railLabel] = useState(() => ({ controlLabel: createControlLabelRef() }))
  const demo = mode === 'demo'
  const simulated = demo || data.mode === 'mock'
  const usable = demo || mode === 'bridge'
  const active = data.channels.find(channel => channel.id === data.active_channel)
  const running = operator.run?.status === 'running'
  const frame = useFrame(active?.id, active?.target_id, mode === 'bridge' && !!active?.capabilities.frame)
  const [capture, setCapture] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [task, setTask] = useState('')
  const stream = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (capture !== null) stream.current?.focus()
  }, [capture])

  useEffect(() => {
    if (explicitDemo) return
    let timer: ReturnType<typeof setTimeout> | undefined
    const controller = new AbortController()
    async function poll() {
      const started = revision.current
      try {
        if (!busy.current) {
          const [channels, state, registry] = await Promise.all([request<Channels>('/api/channels', undefined, controller.signal), request<Operator>('/api/operator', undefined, controller.signal), request<Devices>('/api/devices', undefined, controller.signal)])
          if (controller.signal.aborted) return
          if (!busy.current && started === revision.current) {
            setData(channels); setOperator(state); setDevices(registry); setMode('bridge')
          }
        }
      } catch {
        if (controller.signal.aborted || busy.current || started !== revision.current) return
        setMode('lost'); setCapture(null)
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 1250)
      }
    }
    void poll()
    return () => { controller.abort(); if (timer) clearTimeout(timer) }
  }, [])

  function append(id: number, kind: string, message: string, source = 'Operator') {
    setOperator(state => ({ ...state, events: [...state.events.slice(-199), { id: crypto.randomUUID(), at: Date.now(), source, kind, message, channel_id: id }] }))
  }
  function updateChannel(id: number, patch: Partial<Channel>) {
    setData(state => ({ ...state, channels: state.channels.map(channel => channel.id === id ? { ...channel, ...patch } : channel) }))
  }
  async function mutate(action: () => Promise<void>): Promise<boolean> {
    if (busy.current || !usable) return false
    busy.current = true; revision.current++; setPending(true); setMessage('')
    try { await action(); return true } catch (error) { setMessage(errorText(error)); return false }
    finally { busy.current = false; setPending(false) }
  }
  function manageDevice(path: string, body?: object, method?: Method) {
    return mutate(async () => {
      await request(path, body, undefined, method)
      const [registry, channels, state] = await Promise.all([request<Devices>('/api/devices'), request<Channels>('/api/channels'), request<Operator>('/api/operator')])
      setDevices(registry); setData(channels); setOperator(state); setCapture(null)
    })
  }
  function changeChannel(channel: Channel) {
    if (!channel.capabilities.switch || running || channel.id === active?.id) return
    void mutate(async () => {
      if (demo) append(channel.id, 'route', `Selected ${targetName(channel)}`)
      else await request(`/api/channels/${channel.id}/switch`, {}, undefined, undefined, targetHeader(channel))
      setData(state => ({ ...state, active_channel: channel.id })); setCapture(null)
    })
  }
  function relay(action: 'power' | 'pair' | 'disconnect', enabled?: boolean) {
    if (!active?.capabilities[action] || running) return
    const id = active.id
    void mutate(async () => {
      if (demo) {
        const label = action === 'power' ? `${enabled ? 'Enabled' : 'Disabled'} TPS22918 rail` : action === 'pair' ? 'Opened pairing window' : 'Disconnected BLE peer'
        if (action === 'power') updateChannel(id, { power_enabled: enabled, ...(!enabled && { connected: false }) })
        else if (action === 'disconnect') updateChannel(id, { connected: false })
        append(id, action, label, 'Pebble')
        setMessage(label)
      } else {
        const result = await request<{ effect: string }>(`/api/channels/${id}/${action}`, action === 'power' ? { enabled } : {}, undefined, undefined, targetHeader(active))
        const state = await request<Channels>('/api/channels')
        setData(state); setMessage(effectMessage(result.effect))
      }
    })
  }
  const hidEnabled = !!active?.capabilities.hid && usable && !running && active.power_enabled !== false
  function input(action: Hid, onSuccess?: () => void) {
    if (!active || !hidEnabled) return
    const id = active.id
    void mutate(async () => {
      if (demo) {
        const label = action.action === 'press_key' ? `Pressed ${action.key}` : action.action === 'type_text' ? `Typed ${action.text.length} characters` : action.action === 'tap_absolute' ? 'Tapped the viewport' : 'Moved the pointer'
        append(id, 'hid', label)
      } else {
        const result = await request<{ effect: string }>(`/api/channels/${id}/actions`, action, undefined, undefined, targetHeader(active))
        setMessage(effectMessage(result.effect))
      }
      onSuccess?.()
    })
  }
  function dispatch() {
    if (!active || running || !(simulated || operator.vlm.available) || !task.trim()) return
    const id = active.id
    void mutate(async () => {
      if (demo) {
        append(id, 'task', `Completed sample task: ${task.trim()}`, 'Agent')
        setOperator(state => ({ ...state, run: { id: crypto.randomUUID(), title: task.trim(), status: 'completed', detail: 'Simulation only. No input sent to hardware.' } }))
      } else setOperator(await request('/api/operator/runs', { mode: simulated ? 'demo' : 'vlm', channel_id: id, task: task.trim() }, undefined, undefined, targetHeader(active)))
    })
  }
  function tap(event: MouseEvent<HTMLDivElement>) {
    if (!captureActive || !event.currentTarget.firstElementChild) return
    const bounds = event.currentTarget.firstElementChild.getBoundingClientRect()
    const x = (event.clientX - bounds.left) / bounds.width
    const y = (event.clientY - bounds.top) / bounds.height
    if (x >= 0 && x <= 1 && y >= 0 && y <= 1) input({ action: 'tap_absolute', x: Math.round(x * 32767), y: Math.round(y * 32767) })
  }
  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    if (!captureActive) return
    if (event.key === 'Escape') { setCapture(null); event.currentTarget.blur(); return }
    const key = renderKey(event)
    if (key) { event.preventDefault(); input({ action: 'press_key', key }) }
  }
  const session = mode === 'checking' ? 'Checking bridge' : mode === 'lost' ? 'Bridge disconnected' : simulated ? 'Demo mode' : 'Bridge connected'
  const frameAvailable = !!frame || (demo && !!active?.capabilities.frame)
  const captureActive = capture === `${active?.id}:${active?.target_id}` && hidEnabled && frameAvailable
  useEffect(() => {
    setCapture(null)
  }, [active?.id, active?.target_id, mode, hidEnabled, frameAvailable])

  return <div className="utility">
    <header className="titlebar">
      <div className="brand"><CircuitBoard size={22} strokeWidth={1.65} aria-hidden="true" /><strong>Pebble</strong><span>HID relay</span></div>
      <div className="title-actions"><Appearance /><Recovery demo={simulated} available={mode === 'bridge'} /></div>
    </header>
    <div className="workspace">
      <aside className="sidebar" aria-label="Channel navigation">
        <div className="sidebar-heading"><h2>Channels</h2><span className="mono muted">{data.channels.length || '—'}</span></div>
        <nav className="channel-list" aria-label="HID channels">
          {data.channels.map(channel => {
            const Icon = channel.id === 3 ? Smartphone : channel.id === 4 ? Unplug : Monitor
            return <button key={channel.id} className="channel" type="button" aria-current={channel.id === active?.id ? 'true' : undefined}
              disabled={!usable || pending || running || !channel.capabilities.switch} onClick={() => changeChannel(channel)}>
              <Icon size={17} strokeWidth={1.65} aria-hidden="true" /><span><strong>{targetName(channel)}</strong><small>{connectionLabel(channel)}</small></span><code>{channel.label}</code>
            </button>
          })}
        </nav>
        <div className="sidebar-foot"><span><CircuitBoard size={16} aria-hidden="true" /> Pebble A0</span><small>{devices ? `${devices.capacity.hardware_channels}-channel BLE HID relay` : 'BLE HID relay'}</small><small>{devices ? `Up to ${devices.capacity.paired_limit} remembered devices` : 'Device capacity unavailable'}</small></div>
      </aside>
      <main>
        <div className="work-heading"><div><h1>{active ? targetName(active) : 'Pebble console'}</h1><p>{active ? <><code>{active.label}</code><span className="meta-divider" />BLE HID<span className="meta-divider" />{connectionLabel(active)}</> : 'Choose a channel to begin.'}</p></div>
          <div className="session"><span aria-hidden="true" className={mode === 'bridge' && !simulated ? 'live-dot' : 'demo-dot'} />{session}</div>
        </div>
        {mode === 'lost' && <p className="connection-notice" role="status">The bridge is unavailable. Start the local bridge to reconnect, or <a href="?demo=1">open the standalone demo</a>.</p>}
        <div className="panes">
          <section className="screen" aria-labelledby="screen-title">
            <div className="section-heading"><h2 id="screen-title">Screen</h2><button className="toolbar-button capture-toggle" type="button" aria-pressed={captureActive} disabled={!hidEnabled || (!frame && !(demo && active?.capabilities.frame))}
              onClick={() => setCapture(captureActive ? null : `${active?.id}:${active?.target_id}`)}><MousePointer2 size={14} aria-hidden="true" />{captureActive ? 'Release input' : 'Capture input'}</button></div>
            <div ref={stream} tabIndex={-1} className={`stream${captureActive ? ' capturing' : ''}`} aria-label="Target screen viewport" onClick={tap} onKeyDown={handleKey} onBlur={() => setCapture(null)}>
              {demo && active?.capabilities.frame ? <SampleDesktop channel={active} /> : frame ? <img src={frame} alt={`Screen from ${active?.label ?? 'active channel'}`} draggable={false} /> : <div className="no-frame"><Monitor size={25} strokeWidth={1.4} aria-hidden="true" /><strong>No screen frame</strong><span>{active?.reasons.frame ?? 'Waiting for a screen receiver.'}</span></div>}
            </div>
            <div className="stream-footer"><span>{demo && active?.capabilities.frame ? 'Sample frame' : frame ? 'Receiver frame' : 'No signal'}{captureActive ? ' · Esc to release' : ''}</span><code>{active?.width && active.height ? `${active.width} × ${active.height}` : '—'}</code></div>
          </section>
          <section className="inspector" aria-labelledby="inspector-title">
            <div className="section-heading"><h2 id="inspector-title">Controls</h2></div>
            <div className="rail-row"><div><ShadcnLabelRoot {...rhea} instanceAssociations={railLabel}>Power rail</ShadcnLabelRoot><small><code>TPS22918</code> · {active?.power_enabled == null ? 'Not reported' : active.power_enabled ? 'Enabled' : 'Disabled'}</small></div>
              <Switch {...rhea} size="sm" checked={active?.power_enabled === true} disabled={!usable || pending || running || !active?.capabilities.power} instanceAssociations={railLabel} onCheckedChange={({ checked }) => relay('power', checked)} />
            </div>
            <div className="relay-buttons"><Button {...rhea} size="sm" variant="outline" disabled={!usable || pending || running || !active?.capabilities.pair} onClick={() => relay('pair')}><Bluetooth size={14} aria-hidden="true" /> Pair</Button>
              <Button {...rhea} size="sm" variant="outline" disabled={!usable || pending || running || !active?.capabilities.disconnect || active.connected === false} onClick={() => relay('disconnect')}>Disconnect</Button></div>
            {!simulated && active && !active.capabilities.power && <p className="control-note">{active.reasons.power ?? 'Rail control is unavailable.'}</p>}
            {!simulated && active?.gateway?.local_only && <p className="control-note">{!active.gateway.available ? active.gateway.error : active.gateway.faulted ? 'The gateway stopped forwarding after a hardware error.' : !active.gateway.power_qualified ? 'Radio power is disabled until the supply has been qualified.' : 'Power state reports the local switch. Bluetooth connection and delivery remain unverified.'}</p>}
            <ShadcnTabsRoot {...rhea} defaultValue="input" className="inspector-tabs">
              <ShadcnTabsList {...rhea} variant="line" a11yLabel="Control tools"><ShadcnTabsTrigger {...rhea} value="input">Input</ShadcnTabsTrigger><ShadcnTabsTrigger {...rhea} value="agent">Agent</ShadcnTabsTrigger></ShadcnTabsList>
              <ShadcnTabsContent {...rhea} value="input" className="tool-body">
                <div className="field-label" id="send-text-label">Send text</div>
                <div className="text-row"><ShadcnInputRoot {...rhea} ariaLabel="Send text" value={text} maxLength={1024} disabled={!hidEnabled} placeholder="Type into the target…" onValueChange={({ value }) => setText(value)} /><Button {...rhea} size="sm" variant="secondary" disabled={!hidEnabled || pending || !text} onClick={() => input({ action: 'type_text', text }, () => setText(''))}>Send</Button></div>
                <div className="quick-keys"><span><Keyboard size={15} aria-hidden="true" /> Keys</span>{['Enter', 'Esc', 'Tab'].map(key => <Button {...rhea} key={key} size="xs" variant="outline" disabled={!hidEnabled || pending} onClick={() => input({ action: 'press_key', key })}>{key}</Button>)}</div>
                <div className="quick-keys"><span><MousePointer2 size={15} aria-hidden="true" /> Pointer</span>{([[ArrowLeft, 'left', -24, 0], [ArrowUp, 'up', 0, -24], [ArrowDown, 'down', 0, 24], [ArrowRight, 'right', 24, 0]] as const).map(([Icon, name, dx, dy]) => <Button {...rhea} key={name} size="icon-xs" variant="outline" disabled={!hidEnabled || pending} onClick={() => input({ action: 'move_relative', dx, dy })}><Icon size={14} aria-hidden="true" /><span className="sr-only">Move {name}</span></Button>)}</div>
              </ShadcnTabsContent>
              <ShadcnTabsContent {...rhea} value="agent" className="tool-body">
                <div className="field-label">Task</div>
                <ShadcnTextareaRoot {...rhea} ariaLabel="Agent task" rows={3} value={task} maxLength={1024} placeholder="Describe a task for this channel…" onValueChange={({ value }) => setTask(value)} disabled={!usable || running || !(simulated || operator.vlm.available)} />
                <p className="control-note">{simulated ? 'Runs locally on simulated input.' : operator.vlm.available ? 'Dispatch sends the task and screen to the configured provider.' : 'No agent provider configured.'}</p>
                {running ? <Button {...rhea} size="sm" variant="outline" disabled={pending || !usable} onClick={() => void mutate(async () => setOperator(await request('/api/operator/stop', {})))}><Square size={14} aria-hidden="true" /> Stop</Button> : <Button {...rhea} size="sm" disabled={pending || !usable || !active || !task.trim() || !(simulated || operator.vlm.available)} onClick={dispatch}><Play size={14} aria-hidden="true" /> Dispatch task</Button>}
                {operator.run && <p className="control-note" role="status">{operator.run.status}: {operator.run.detail}</p>}
              </ShadcnTabsContent>
            </ShadcnTabsRoot>
          </section>
        </div>
        {message && <p className="action-message" role="status">{message}</p>}
        <DeviceManager data={devices} disabled={!usable || pending || !!running} preview={demo} onAction={manageDevice} />
        <TraceTable events={operator.events} />
      </main>
    </div>
    <footer className="statusbar"><span>{simulated ? 'Local simulation · No hardware input' : mode === 'bridge' ? 'Local host bridge' : 'Host bridge unavailable'}</span>
      <ShadcnTooltipRoot {...rhea} openDelay={220}><ShadcnTooltipTrigger {...rhea} className="status-help"><Info size={14} aria-hidden="true" />{simulated ? 'About demo mode' : 'About device status'}</ShadcnTooltipTrigger>
        <ShadcnTooltipContent {...rhea} side="top" align="end">{simulated ? 'This session does not send commands to hardware.' : 'A UART write does not confirm device delivery.'}</ShadcnTooltipContent></ShadcnTooltipRoot>
    </footer>
  </div>
}
