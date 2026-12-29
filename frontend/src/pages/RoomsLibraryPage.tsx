import { useState } from 'react'
import { Building2, Clock, Plus, Trash2, Upload } from 'lucide-react'
import { api, formatVnd, type Room } from '../api/client'

interface Props {
  rooms: Room[]
  onRefresh: () => Promise<void>
}

export function RoomsLibraryPage({ rooms, onRefresh }: Props) {
  const [roomCode, setRoomCode] = useState('')
  const [district, setDistrict] = useState('Quận Bình Thạnh')
  const [ward, setWard] = useState('')
  const [roomType, setRoomType] = useState('studio')
  const [priceVnd, setPriceVnd] = useState('4500000')
  const [areaM2, setAreaM2] = useState('26')
  const [amenities, setAmenities] = useState('máy lạnh, tủ lạnh, ban công, giờ giấc tự do')
  const [prosText, setProsText] = useState('')
  const [consText, setConsText] = useState('')
  const [cooldownDays, setCooldownDays] = useState('14')
  const [busy, setBusy] = useState(false)
  const [togglingRoomId, setTogglingRoomId] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const [csvErrors, setCsvErrors] = useState<string[]>([])

  async function handleAddRoom(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setStatusMsg(null)
    try {
      await api.createRoom({
        room_code: roomCode.trim(),
        title: `Phòng ${roomType} ${district}`,
        district: district.trim(),
        ward: ward.trim(),
        room_type: roomType,
        price_vnd: Number(priceVnd),
        area_m2: Number(areaM2),
        amenities: amenities
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        pros_text: prosText.trim(),
        cons_text: consText.trim(),
        cooldown_days: Number(cooldownDays),
      })
      setRoomCode('')
      setProsText('')
      setConsText('')
      setStatusMsg({ type: 'ok', text: 'Đã thêm phòng mới vào kho quản lý.' })
      await onRefresh()
    } catch (err) {
      setStatusMsg({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleCsvUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    setBusy(true)
    setStatusMsg(null)
    setCsvErrors([])
    try {
      const res = await api.importRoomsCsv(file)
      setCsvErrors(res.errors)
      setStatusMsg({
        type: res.created === 0 && res.errors.length > 0 ? 'err' : 'ok',
        text: `Import CSV xong: thêm ${res.created} phòng, bỏ qua ${res.skipped} mã trùng${
          res.errors.length ? `, ${res.errors.length} dòng lỗi.` : '.'
        }`,
      })
      await onRefresh()
    } catch (err) {
      setStatusMsg({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
      e.target.value = ''
    }
  }

  async function handleDeleteRoom(room: Room) {
    if (!window.confirm(`Xóa phòng ${room.room_code}?`)) return
    setBusy(true)
    setStatusMsg(null)
    try {
      await api.deleteRoom(room.id)
      setStatusMsg({ type: 'ok', text: `Đã xóa phòng ${room.room_code}.` })
      await onRefresh()
    } catch (err) {
      setStatusMsg({ type: 'err', text: (err as Error).message })
    } finally {
      setBusy(false)
    }
  }

  async function handleToggleStatus(room: Room) {
    if (togglingRoomId === room.id) return
    const nextStatus = room.status === 'AVAILABLE' ? 'RENTED' : 'AVAILABLE'
    setTogglingRoomId(room.id)
    setStatusMsg(null)
    try {
      const updated = await api.updateRoom(room.id, { status: nextStatus })
      if (nextStatus === 'RENTED' && (updated.cancelled_jobs ?? 0) > 0) {
        setStatusMsg({
          type: 'ok',
          text: `Đã chuyển phòng ${room.room_code} sang Đã thuê và tự động hủy ${updated.cancelled_jobs} lịch đăng chờ.`,
        })
      }
      await onRefresh()
    } catch (err) {
      setStatusMsg({ type: 'err', text: (err as Error).message })
    } finally {
      setTogglingRoomId(null)
    }
  }

  return (
    <div className="space-y-6">
      {statusMsg ? (
        <div
          role="status"
          aria-live="polite"
          className={`rounded-lg border px-4 py-3 text-sm break-words [overflow-wrap:anywhere] ${
            statusMsg.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {statusMsg.text}
        </div>
      ) : null}

      {csvErrors.length > 0 ? (
        <div
          role="alert"
          className="rounded-lg border border-amber-500/40 bg-amber-950/25 px-4 py-3 text-xs text-amber-200 space-y-1.5"
        >
          <p className="font-semibold">Chi tiết dòng lỗi khi import CSV ({csvErrors.length}):</p>
          <ul className="list-disc pl-5 space-y-0.5 max-h-40 overflow-y-auto">
            {csvErrors.map((errLine, idx) => (
              <li key={idx} className="break-words [overflow-wrap:anywhere]">
                {errLine}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {/* Add Room Form + CSV Bulk Import */}
      <form
        onSubmit={handleAddRoom}
        aria-labelledby="add-room-heading"
        className="rounded-xl border border-slate-800 bg-slate-900/80 p-5 space-y-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="add-room-heading" className="text-base font-semibold text-slate-100 flex items-center gap-2">
            <Building2 className="h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
            Thêm phòng trọ vào kho (dùng sinh caption chuẩn SEO &amp; theo dõi Cooldown)
          </h2>

          <label className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-emerald-500 cursor-pointer">
            <Upload className="h-3.5 w-3.5" aria-hidden="true" />
            Import CSV hàng loạt
            <input type="file" accept=".csv" onChange={handleCsvUpload} className="visually-hidden" />
          </label>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <div>
            <label htmlFor="room-code" className="block text-xs text-slate-300 mb-1">
              Mã phòng *
            </label>
            <input
              id="room-code"
              name="room_code"
              required
              autoCorrect="off"
              spellCheck={false}
              value={roomCode}
              onChange={(e) => setRoomCode(e.target.value)}
              placeholder="VD: BT-P25-302"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-district" className="block text-xs text-slate-300 mb-1">
              Quận / Huyện *
            </label>
            <input
              id="room-district"
              name="district"
              required
              value={district}
              onChange={(e) => setDistrict(e.target.value)}
              placeholder="VD: Quận Bình Thạnh"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-ward" className="block text-xs text-slate-300 mb-1">
              Phường / Khu vực
            </label>
            <input
              id="room-ward"
              name="ward"
              value={ward}
              onChange={(e) => setWard(e.target.value)}
              placeholder="VD: Phường 25 (gần HUTECH)"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-type" className="block text-xs text-slate-300 mb-1">
              Loại phòng
            </label>
            <select
              id="room-type"
              name="room_type"
              value={roomType}
              onChange={(e) => setRoomType(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            >
              <option value="studio">Studio</option>
              <option value="duplex">Duplex (có gác)</option>
              <option value="bancong">Phòng có ban công</option>
              <option value="cuaso">Phòng cửa sổ lớn</option>
              <option value="1pn">Căn hộ 1PN</option>
              <option value="ktx">Ký túc xá / Sleepbox</option>
            </select>
          </div>

          <div>
            <label htmlFor="room-price" className="block text-xs text-slate-300 mb-1">
              Giá thuê (VNĐ/tháng) *
            </label>
            <input
              id="room-price"
              name="price_vnd"
              type="text"
              inputMode="numeric"
              pattern="\d+"
              required
              value={priceVnd}
              onChange={(e) => setPriceVnd(e.target.value.replace(/\D/g, ''))}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-area" className="block text-xs text-slate-300 mb-1">
              Diện tích (m²)
            </label>
            <input
              id="room-area"
              name="area_m2"
              type="text"
              inputMode="decimal"
              value={areaM2}
              onChange={(e) => setAreaM2(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-cooldown" className="block text-xs text-slate-300 mb-1">
              Cooldown giãn cách (ngày)
            </label>
            <input
              id="room-cooldown"
              name="cooldown_days"
              type="text"
              inputMode="numeric"
              value={cooldownDays}
              onChange={(e) => setCooldownDays(e.target.value.replace(/\D/g, ''))}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-amenities" className="block text-xs text-slate-300 mb-1">
              Tiện ích (cách bằng dấu phẩy)
            </label>
            <input
              id="room-amenities"
              name="amenities"
              value={amenities}
              onChange={(e) => setAmenities(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <label htmlFor="room-pros" className="block text-xs text-slate-300 mb-1">
              Điểm cộng thực tế (giúp review chân thật, giữ người xem)
            </label>
            <input
              id="room-pros"
              name="pros_text"
              value={prosText}
              onChange={(e) => setProsText(e.target.value)}
              placeholder="VD: ban công rộng đón gió, khu bếp tách riêng không ám mùi"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
          <div>
            <label htmlFor="room-cons" className="block text-xs text-slate-300 mb-1">
              Điểm trừ nhỏ trung thực (tăng độ tin cậy &amp; bình luận)
            </label>
            <input
              id="room-cons"
              name="cons_text"
              value={consText}
              onChange={(e) => setConsText(e.target.value)}
              placeholder="VD: thang bộ lên lầu 3 hoặc hẻm nhỏ đoạn cuối"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
          <p className="min-w-0 max-w-full text-[11px] text-slate-500 [overflow-wrap:anywhere]">
            Cột CSV mẫu:{' '}
            <code className="[overflow-wrap:anywhere]">
              room_code,<wbr />district,<wbr />ward,<wbr />room_type,<wbr />price_vnd,<wbr />area_m2,<wbr />amenities,<wbr />pros_text,<wbr />cons_text
            </code>
          </p>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            Lưu phòng vào kho
          </button>
        </div>
      </form>

      {/* Responsive Semantic Rooms Table */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="rooms-table-caption"
          className="table-wrapper"
        >
          <table className="responsive-table text-left text-sm">
            <caption id="rooms-table-caption" className="text-left text-sm font-semibold text-slate-200 mb-3">
              Kho phòng trọ hiện có ({rooms.length} phòng)
            </caption>
            <thead className="bg-slate-950 text-xs uppercase text-slate-400">
              <tr>
                <th scope="col" className="px-3 py-2.5">Mã phòng</th>
                <th scope="col" className="px-3 py-2.5">Khu vực &amp; Loại</th>
                <th scope="col" className="px-3 py-2.5">Giá / Diện tích</th>
                <th scope="col" className="px-3 py-2.5">Cooldown chống trùng</th>
                <th scope="col" className="px-3 py-2.5">Trạng thái</th>
                <th scope="col" className="px-3 py-2.5 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {rooms.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-3 py-8 text-center text-slate-500">
                    Chưa có phòng nào. Thêm phòng đầu tiên ở biểu mẫu phía trên.
                  </td>
                </tr>
              ) : (
                rooms.map((room) => (
                  <tr key={room.id} className="hover:bg-slate-800/30">
                    <th scope="row" className="px-3 py-3 font-mono text-emerald-300 font-semibold break-words [overflow-wrap:anywhere]">
                      {room.room_code}
                      <span className="block font-sans text-[11px] font-normal text-slate-400">
                        {room.video_count} video
                      </span>
                    </th>
                    <td data-label="Khu vực" className="px-3 py-3">
                      <div className="table-cell-value min-w-0 text-right sm:text-left">
                        <span className="block text-slate-100 font-medium">{room.district}</span>
                        <span className="block text-xs text-slate-400">
                          {room.ward ? `${room.ward} • ` : ''}
                          {room.room_type}
                        </span>
                      </div>
                    </td>
                    <td data-label="Giá" className="px-3 py-3">
                      <div className="table-cell-value min-w-0 text-right sm:text-left">
                        <span className="block text-slate-100 font-medium">{formatVnd(room.price_vnd)}</span>
                        <span className="block text-xs text-slate-400">{room.area_m2} m²</span>
                      </div>
                    </td>
                    <td data-label="Cooldown" className="px-3 py-3">
                      {room.cooldown_remaining_days > 0 ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs text-amber-300">
                          <Clock className="h-3 w-3" aria-hidden="true" />
                          Còn {room.cooldown_remaining_days} ngày
                        </span>
                      ) : (
                        <span className="inline-flex rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs text-emerald-300">
                          Sẵn sàng đăng
                        </span>
                      )}
                    </td>
                    <td data-label="Trạng thái" className="px-3 py-3">
                      <button
                        type="button"
                        disabled={togglingRoomId === room.id}
                        onClick={() => handleToggleStatus(room)}
                        className={`rounded-full px-2.5 py-1 text-xs font-medium disabled:opacity-50 ${
                          room.status === 'AVAILABLE'
                            ? 'bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25'
                            : 'bg-slate-700 text-slate-300 hover:bg-slate-600'
                        }`}
                      >
                        {room.status === 'AVAILABLE' ? 'Còn trống' : 'Đã thuê'}
                      </button>
                    </td>
                    <td data-label="Thao tác" className="px-3 py-3 text-right">
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Xóa phòng ${room.room_code}`}
                        onClick={() => handleDeleteRoom(room)}
                        className="rounded border border-slate-700 p-1.5 text-slate-400 hover:text-rose-400 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
