import React, { useEffect, useId, useRef, useState } from 'react';
import { requestJson } from '../api/apiClient.js';
import './equipment-create.css';

const photoTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);
const maxPhotoBytes = 2 * 1024 * 1024;
const validPhoto = file => file?.size > 0 && file.size <= maxPhotoBytes && photoTypes.has(file.type);

function readPhoto(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => reject(new Error('photo_read_failed'));
    reader.readAsDataURL(file);
  });
}

export default function EquipmentCreateForm({ onCreated, onCancel }) {
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [photoFile, setPhotoFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const photoHint = useId();

  useEffect(() => {
    if (!validPhoto(photoFile)) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(photoFile);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [photoFile]);

  function cancel(event) {
    event.currentTarget.form.reset();
    setPhotoFile(null);
    setError('');
    setResult(null);
    onCancel();
  }

  async function submit(event) {
    event.preventDefault();
    if (submitting.current || blocked) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const name = fields.get('name').trim();
    const category = fields.get('category').trim();
    const dailyRate = Number(fields.get('daily_rate'));
    const quantity = Number(fields.get('initial_quantity'));
    const photo = fields.get('photo');
    setResult(null);
    setError('');

    if (!name || !category || !Number.isSafeInteger(dailyRate) || dailyRate < 0) {
      setError('請輸入器材名稱、分類，以及非負整數的每日租金。');
      return;
    }

    if (!Number.isInteger(quantity) || quantity < 1 || quantity > 100) {
      setError('請輸入 1～100 台。');
      return;
    }

    if (photo?.name && !validPhoto(photo)) {
      setError('請選擇 2 MB 以內的 JPEG、PNG 或 WebP 照片。');
      return;
    }

    submitting.current = true;
    setBusy(true);
    try {
      const photoBase64 = photo?.name ? await readPhoto(photo) : null;
      const row = await requestJson('/api/v1/equipment', {
        method: 'POST',
        body: {
          name,
          category,
          daily_rate: dailyRate,
          initial_quantity: quantity,
          description: fields.get('description').trim(),
          is_listed: fields.has('is_listed'),
          photo_base64: photoBase64,
        },
      });
      if (!Number.isSafeInteger(row?.equipment_id) || row.equipment_id < 1 || row.units_created !== quantity) {
        throw new Error('invalid_response');
      }
      onCreated(row);
      setResult(row);
      form.reset();
      setPhotoFile(null);
      submitting.current = false;
    } catch (failure) {
      if (failure.code === 'permission_denied' || failure.code === 'authentication_required'
          || failure.code === 'account_inactive') {
        setError('請確認登入狀態與器材管理權限。');
      } else if (failure.message === 'photo_read_failed') {
        setError('無法讀取照片，請重新選擇檔案。');
      } else if (failure.code === 'validation_error') {
        setError('請確認器材欄位與照片格式。');
      } else {
        setError('無法確認新增結果，請先核對資料，再重新開啟本頁。');
        setBlocked(true);
      }
      submitting.current = false;
    } finally {
      setBusy(false);
    }
  }

  return <section className="booking-card equipment-create">
    <h2>新增租借器材</h2>
    {result && <p className="equipment-create-success" role="status">已新增「{result.name}」，已建立 {result.units_created} 台實體器材。</p>}
    {error && <p className="booking-error" role="alert">{error}</p>}
    <form onSubmit={submit}>
      <fieldset disabled={busy || blocked} className="equipment-create-fields">
        <div className="equipment-create-layout">
          <div className="equipment-create-info">
            <label>器材名稱<input name="name" required maxLength={200} /></label>
            <label>分類<input name="category" required maxLength={100} /></label>
            <label>每日租金（NT$）<input name="daily_rate" type="number" min={0} max={Number.MAX_SAFE_INTEGER} step={1} required /></label>
            <label>初始庫存（台）<input name="initial_quantity" type="number" min={1} max={100} step={1} defaultValue={1} required /></label>
            <label className="equipment-create-description">
              器材介紹 <textarea name="description" maxLength={2000} rows={4} />
            </label>
          </div>
          <div className="equipment-create-media">
            <label>
              器材照片
              <input name="photo" type="file" accept="image/jpeg,image/png,image/webp"
                aria-describedby={photoHint} onChange={event => setPhotoFile(event.target.files[0] ?? null)} />
            </label>
            <p id={photoHint}>選填。JPEG、PNG 或 WebP，最多 2 MB。</p>
            {previewUrl && <img className="equipment-create-preview" src={previewUrl} alt="待上傳的器材照片預覽" />}
          </div>
        </div>
      </fieldset>
      <div className="equipment-create-actions">
        <label className="equipment-create-listed">
          <input name="is_listed" type="checkbox" defaultChecked disabled={busy || blocked} />
          <span>立即上架<small>讓顧客在瀏覽器材時看見此型號。</small></span>
        </label>
        <div className="equipment-create-buttons">
          <button type="button" className="booking-secondary" disabled={busy} onClick={cancel}>取消</button>
          <button type="submit" className="primary" disabled={busy || blocked}>{busy ? '新增中…' : '新增器材'}</button>
        </div>
      </div>
    </form>
  </section>;
}
