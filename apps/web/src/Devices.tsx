import { createControlLabelRef } from '@proto.ui/core'
import { useState, type FormEvent } from 'react'
import { Monitor, Plus, Search, Smartphone } from 'lucide-react'
import {
  ShadcnButton as Button, ShadcnSwitch as Switch, ShadcnLabelRoot as Label, ShadcnInputRoot as Input,
  ShadcnSelectRoot, ShadcnSelectTrigger, ShadcnSelectValue, ShadcnSelectContent, ShadcnSelectSurface,
  ShadcnSelectViewport, ShadcnSelectItem, ShadcnSelectItemText,
} from '../proto-ui/components/react'
import type { Device, Devices, Method } from './model'

const rhea = { styleProfile: 'rhea' } as const
const deviceIDPattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$/
type Props = {
  data: Devices | null; disabled: boolean; preview: boolean;
  onAction: (path: string, body?: object, method?: Method) => Promise<boolean>;
}
const pathFor = (device: Device) => `/api/devices/${encodeURIComponent(device.id)}`

export function DeviceManager({ data, disabled, preview, onAction }: Props) {
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [id, setId] = useState('')
  const [page, setPage] = useState(0)
  const [forgetting, setForgetting] = useState<string | null>(null)
  const [roamLabel] = useState(() => ({ controlLabel: createControlLabelRef() }))
  const locked = disabled || preview
  const capacity = data?.capacity
  const filtered = data?.devices.filter(device => `${device.name} ${device.id} ${device.kind}`.toLowerCase().includes(query.toLowerCase())) ?? []
  const pages = Math.max(1, Math.ceil(filtered.length / 8))
  const currentPage = Math.min(page, pages - 1)
  const shown = filtered.slice(currentPage * 8, currentPage * 8 + 8)
  async function add(event?: FormEvent) {
    event?.preventDefault()
    if (!name.trim() || !deviceIDPattern.test(id)) return
    if (await onAction('/api/devices', { id, name: name.trim(), kind: 'desktop', width: 1280, height: 720, auto_connect: false })) {
      setAdding(false); setName(''); setId(''); setQuery(''); setPage(0)
    }
  }
  return <section className="devices" aria-labelledby="devices-title">
    <div className="section-heading"><div><h2 id="devices-title">Devices</h2><p className="control-note">
      {capacity ? `${capacity.paired_count} / ${capacity.paired_limit} remembered · ${capacity.connected_count ?? 'Unverified'} / ${capacity.active_limit} connected` : 'Waiting for the device registry.'}
    </p></div><Button {...rhea} size="sm" variant="outline" disabled={locked || !data?.capabilities.register || (!!capacity && capacity.paired_count >= capacity.paired_limit)} onClick={() => setAdding(!adding)}><Plus size={14} aria-hidden="true" />Add device</Button></div>
    <div className="device-toolbar">
      <div className="device-search"><Search size={15} aria-hidden="true" /><Input {...rhea} ariaLabel="Search devices" placeholder="Search devices…" value={query} onValueChange={({ value }) => { setQuery(value); setPage(0) }} /></div>
      {capacity && <div className="capacity-control"><span>Connection limit</span><ShadcnSelectRoot {...rhea} value={String(capacity.active_limit)} onValueChange={({ value }) => void onAction('/api/product', { active_limit: Number(value) }, 'PATCH')}>
        <ShadcnSelectTrigger {...rhea} size="sm" accessibleLabel="Connection limit" disabled={locked}><ShadcnSelectValue {...rhea} /></ShadcnSelectTrigger>
        <ShadcnSelectContent {...rhea} position="popper"><ShadcnSelectSurface {...rhea}><ShadcnSelectViewport {...rhea}>
          {Array.from({ length: capacity.hardware_channels }, (_, index) => index + 1).map(count => <ShadcnSelectItem {...rhea} key={count} value={String(count)} textValue={String(count)}><ShadcnSelectItemText {...rhea}>{count}</ShadcnSelectItemText></ShadcnSelectItem>)}
        </ShadcnSelectViewport></ShadcnSelectSurface></ShadcnSelectContent>
      </ShadcnSelectRoot><small>{capacity.hardware_channels} installed</small></div>}
      <div className="roaming-control"><Label {...rhea} instanceAssociations={roamLabel}>Auto roam</Label><Switch {...rhea} size="sm" instanceAssociations={roamLabel} checked={data?.roaming.enabled ?? false} disabled={locked || !data?.capabilities.roam} onCheckedChange={({ checked }) => void onAction('/api/roaming', { enabled: checked }, 'PATCH')} /></div>
    </div>
    {preview ? <p className="control-note">Device registry preview. Start the local bridge to manage devices, connection limits and casting.</p> : data && !data.capabilities.connect ? <p className="control-note">Devices can be remembered here. This firmware has no connection telemetry or roaming gateway; live connections remain unverified.</p> : data?.roaming.enabled && <p className="control-note">Eligible devices rotate through idle channels. Pinned devices and the active input target stay connected.</p>}
    {adding && <form className="device-add" onSubmit={event => void add(event)}>
      <Input {...rhea} ariaLabel="Device name" placeholder="Device name" value={name} maxLength={100} disabled={locked} onValueChange={({ value }) => setName(value)} />
      <Input {...rhea} ariaLabel="Device ID" placeholder="device-id" value={id} maxLength={64} disabled={locked} onValueChange={({ value }) => setId(value)} />
      <Button {...rhea} size="sm" disabled={locked || !name.trim() || !deviceIDPattern.test(id)} onClick={() => void add()}>Remember device</Button>
      <Button {...rhea} size="sm" variant="ghost" onClick={() => setAdding(false)}>Cancel</Button>
      <p className="control-note">Start the stable ID with a letter or number; dots, underscores and hyphens are also allowed. Remembering a device does not complete Bluetooth pairing.</p>
    </form>}
    <div className="device-list" aria-label="Remembered devices">
      {shown.map(device => {
        const Icon = device.kind === 'mobile' ? Smartphone : Monitor
        const companion = device.companion
        const pendingStart = companion?.pending?.action === 'start_cast'
        const pendingStop = companion?.pending?.action === 'stop_cast'
        const casting = companion?.session.state === 'running' || companion?.session.state === 'starting'
        const canCast = companion?.online && companion.capabilities.casting
        const stopCast = casting || pendingStart
        return <article className="device-row" key={device.id} aria-label={device.name} data-active={device.id === data?.active_device ? 'true' : undefined}>
          <Icon size={18} strokeWidth={1.6} aria-hidden="true" />
          <div className="device-identity"><strong>{device.name}</strong><small>{device.id} · {device.connected === true ? `Connected · CH${device.channel}` : device.connected === null ? 'Connection unverified' : 'Remembered'}{device.bond_state === 'unverified' ? ' · Bond unverified' : ''}</small>
            {companion?.enrolled && <small>{companion.online ? 'Companion online' : 'Companion offline'}{companion.session.state !== 'idle' ? ` · Cast ${companion.session.state}` : ''}{companion.session.detail ? ` · ${companion.session.detail}` : ''}</small>}
          </div>
          <div className="device-actions">
            <Button {...rhea} size="xs" variant={device.pinned ? 'secondary' : 'ghost'} disabled={locked} aria-pressed={device.pinned} onClick={() => void onAction(pathFor(device), { pinned: !device.pinned }, 'PATCH')}>{device.pinned ? 'Pinned' : 'Pin'}</Button>
            <Button {...rhea} size="xs" variant={device.auto_connect ? 'secondary' : 'ghost'} disabled={locked} aria-pressed={device.auto_connect} onClick={() => void onAction(pathFor(device), { auto_connect: !device.auto_connect }, 'PATCH')}>{device.auto_connect ? 'Roam on' : 'Roam off'}</Button>
            {companion?.enrolled && <><Button {...rhea} size="xs" variant={device.auto_cast ? 'secondary' : 'ghost'} disabled={locked} aria-pressed={device.auto_cast} onClick={() => void onAction(pathFor(device), { auto_cast: !device.auto_cast }, 'PATCH')}>Auto cast {device.auto_cast ? 'on' : 'off'}</Button>
              <Button {...rhea} size="xs" variant="outline" disabled={locked || pendingStop || (!stopCast && !canCast)} onClick={() => void onAction(`${pathFor(device)}/cast`, { action: stopCast ? 'stop' : 'start' })}>{pendingStop ? 'Stop queued' : pendingStart ? 'Cancel cast' : casting ? 'Stop cast' : 'Start cast'}</Button></>}
            <Button {...rhea} size="xs" variant="outline" disabled={locked || !data?.capabilities.connect || device.id === data.active_device} onClick={() => void onAction(`${pathFor(device)}/select`, {})}>{device.id === data?.active_device ? 'Selected' : device.connected ? 'Open' : 'Connect'}</Button>
            {device.connected === true && <Button {...rhea} size="xs" variant="ghost" disabled={locked || !data?.capabilities.disconnect} onClick={() => void onAction(`${pathFor(device)}/disconnect`, {})}>Disconnect</Button>}
            <Button {...rhea} size="xs" variant="ghost" disabled={locked || device.connected === true} onClick={() => setForgetting(forgetting === device.id ? null : device.id)}>Forget</Button>
          </div>
          {forgetting === device.id && <div className="forget-confirm"><span>Forget {device.name} and its companion enrollment?</span><Button {...rhea} size="xs" variant="outline" disabled={locked} onClick={() => void onAction(pathFor(device), undefined, 'DELETE').then(ok => { if (ok) setForgetting(null) })}>Confirm forget</Button><Button {...rhea} size="xs" variant="ghost" onClick={() => setForgetting(null)}>Cancel</Button></div>}
        </article>
      })}
      {!shown.length && <p className="device-empty">{data ? query ? 'No devices match your search.' : 'No remembered devices. Add a device to get started.' : 'Device registry is unavailable.'}</p>}
    </div>
    {pages > 1 && <div className="device-pagination"><span>{filtered.length} devices · Page {currentPage + 1} of {pages}</span><Button {...rhea} size="xs" variant="outline" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Previous</Button><Button {...rhea} size="xs" variant="outline" disabled={currentPage + 1 >= pages} onClick={() => setPage(currentPage + 1)}>Next</Button></div>}
  </section>
}
