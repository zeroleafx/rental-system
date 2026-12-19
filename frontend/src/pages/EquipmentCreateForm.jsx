import React, { useRef, useState } from 'react';
import { requestJson } from '../api/apiClient.js';

const photoTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);

function readPhoto(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => reject(new Error('photo_read_failed'));
    reader.readAsDataURL(file);
  });
}

export default function EquipmentCreateForm({ onCreated }) {
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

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

    if (photo?.name && (!photo.size || photo.size > 2 * 1024 * 1024 || !photoTypes.has(photo.type))) {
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

  return <section className="booking-card">
    <h2>新增租借器材</h2>
    {result && <p role="status">已新增「{result.name}」，已建立 {result.units_created} 台實體器材。</p>}
    {error && <p className="booking-error" role="alert">{error}</p>}
    <form className="admin-filters unit-form" onSubmit={submit}>
      <fieldset disabled={busy || blocked} className="admin-filters equipment-create-fields">
        <label>器材名稱<input name="name" required maxLength={200} /></label>
        <label>分類<input name="category" required maxLength={100} /></label>
        <label>每日租金（NT$）<input name="daily_rate" type="number" min={0} max={Number.MAX_SAFE_INTEGER} step={1} required /></label>
        <label>器材台數<input name="initial_quantity" type="number" min={1} max={100} step={1} defaultValue={1} required /></label>
        <label>器材照片<input name="photo" type="file" accept="image/jpeg,image/png,image/webp" /></label>
        <label>器材介紹<textarea name="description" maxLength={2000} /></label>
        <label className="equipment-create-listed"><input name="is_listed" type="checkbox" defaultChecked />立即上架</label>
        <button type="submit" className="booking-secondary">{busy ? '新增中…' : '新增器材'}</button>
      </fieldset>
    </form>
  </section>;
}
