import React, { useState } from 'react';

const sampleMedia = new Map([
  ['Canon EOS R6', {
    file: 'Canon_R6_und_RF_85_1%2C2-8068.jpg',
    src: 'https://thumb.wikimedia.org/wikipedia/commons/thumb/8/8d/Canon_R6_und_RF_85_1%2C2-8068.jpg/960px-Canon_R6_und_RF_85_1%2C2-8068.jpg',
    author: 'GodeNehler',
    caption: '照片中的鏡頭為搭配示意。',
    description: '採用 Canon RF 接環的全片幅無反相機，適合拍攝人像、活動及日常影像。',
  }],
  ['Canon RF 24-105mm', {
    file: 'Canon_RF24-105mm_F4_L_IS_USM_07_sep_2018.jpg',
    src: 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/80/Canon_RF24-105mm_F4_L_IS_USM_07_sep_2018.jpg/500px-Canon_RF24-105mm_F4_L_IS_USM_07_sep_2018.jpg',
    author: '昼落ち',
    description: '從廣角到中望遠的標準變焦鏡頭，適合旅行、人物和活動拍攝。使用前可確認相機是否支援 Canon RF 接環。',
  }],
  ['Manfrotto Befree', {
    file: 'Stativ_Manfrotto_Befree_%28Julian_Fischer%29_1.jpg',
    src: 'https://thumb.wikimedia.org/wikipedia/commons/thumb/5/5b/Stativ_Manfrotto_Befree_%28Julian_Fischer%29_1.jpg/500px-Stativ_Manfrotto_Befree_%28Julian_Fischer%29_1.jpg',
    author: 'Julian Fischer',
    description: '可折疊的旅行腳架，適合外拍時固定相機，例如拍長曝光照片或合照。',
  }],
  // 這幾筆示範照片會記錄 Wikimedia 的檔名、作者和來源。
  // 部分型號也附簡短介紹，供詳情頁在缺少正式介紹時使用。
  ['Sony A7 IV', {
    src: new URL('./photos/sony-a7-iv.jpg', import.meta.url).href,
  }],
  ['Canon EOS R7', {
    src: new URL('./photos/Canon EOS R7.jpg', import.meta.url).href,
  }],
  ['Sony ZV-E10', {
    src: new URL('./photos/sony-zv-e10.jpg', import.meta.url).href,
  }],
  ['Fujifilm X-T5', {
    src: new URL('./photos/fujifilm-x-t5.jpg', import.meta.url).href,
  }],
  ['Canon RF 50mm F1.8 STM', {
    src: new URL('./photos/canon-rf-50mm.jpg', import.meta.url).href,
  }],
  ['Sony FE 24-70mm F2.8 GM II', {
    src: new URL('./photos/sony-fe-24-70mm.jpg', import.meta.url).href,
  }],
  ['Sigma 18-50mm F2.8 DC DN (Sony E)', {
    src: new URL('./photos/sigma-18-50mm.jpg', import.meta.url).href,
  }],
  ['DJI RS 3 Mini', {
    src: new URL('./photos/dji-rs-3-mini.jpg', import.meta.url).href,
  }],
  ['Godox SL60W', {
    src: new URL('./photos/godox-sl60w.jpg', import.meta.url).href,
  }],
  ['amaran 100d', {
    src: new URL('./photos/amaran-100d.jpg', import.meta.url).href,
  }],
  ['RODE Wireless GO II', {
    src: new URL('./photos/rode-wireless-go-ii.jpg', import.meta.url).href,
  }],
  ['Zoom H5', {
    src: new URL('./photos/zoom-h5.jpg', import.meta.url).href,
  }],
]);
// 其餘型號依器材名稱對照專案內的照片檔。
// new URL 會在前端建置時把本機檔案轉成可載入的網址。

function mediaFor(name) {
  return sampleMedia.get(name.trim().replace(/[–—]/g, '-'));
}
// mediaFor 依器材名稱找對應的照片資料。
// 比對前先去除首尾空白，再把不同的破折號統一，避免同型號因字元格式而找不到。

export function equipmentDescription(item) {
  const description = item.description?.trim();
  if (description && description !== 'Demo equipment') return description;
  return mediaFor(item.name)?.description ?? '';
}
// equipmentDescription 優先顯示資料庫提供的器材介紹。
// 如果介紹是空白或只有示範字樣，就查找本機對照表的補充介紹。

export function EquipmentPhoto({ name, uploadedUrl, showCredit = false }) {
  const photo = uploadedUrl ? { src: uploadedUrl } : mediaFor(name);
  const [failed, setFailed] = useState(false);

  if (!photo || failed) {
    return <div className="equipment-photo equipment-photo-empty">暫無照片</div>;
  }
  // 照片未設定或載入失敗時，顯示「暫無照片」。
  // 占位區會沿用照片樣式，讓器材卡片維持原本的大小。

  return (
    <figure className="equipment-photo">
      <img src={photo.src} alt={showCredit ? name : ''} loading={showCredit ? 'eager' : 'lazy'}
        referrerPolicy="no-referrer" onError={() => setFailed(true)} />
      {/* 列表照片延後載入，詳情照片則優先載入。
        圖片發生錯誤時更新 failed，下一次顯示會改用占位區。 */}
      {showCredit && photo.file && photo.author && (
        <figcaption>
          {photo.caption && <span>{photo.caption} </span>}
          <a href={`https://commons.wikimedia.org/wiki/File:${photo.file}`}>照片：{photo.author}</a>
          {' · '}
          <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>
        </figcaption>
      )}
      {/* 只有需要展示來源，而且資料有 Wikimedia 檔名與作者時，才顯示署名。
        這樣本機照片缺少作者欄位時，畫面不會產生空白或無效的來源連結。 */}
    </figure>
  );
}
// EquipmentPhoto 讓首頁、列表與詳情能共用器材照片的顯示方式。
// 各頁只要提供器材名稱和需要的顯示設定，就能使用相同的備用畫面。
