import React from 'react';
import heroCamera from './photos/sony-a7-iv.jpg';
import StoreInformation from './StoreInformation.jsx';
// 這裡引入首頁使用的 Sony A7 IV 照片和門市資訊元件。
// 照片用在首頁主視覺，門市資訊則放在服務區下方。

export default function CustomerHome({ onPending, accountLink, access }) {
  // Management accounts cannot book, so their card opens the management side instead.
  const records = access.adminBookings
    ? { title: '租借管理', text: '查看所有訂單，處理取件、歸還與取消申請。', href: '#admin/bookings', link: '前往租借管理' }
    : access.overview
      ? { title: '管理後台', text: '查看目前帳號可以使用的管理功能。', href: '#admin', link: '前往管理概覽' }
      : { title: '租借紀錄', text: '查看預約進度和歸還紀錄。', href: '#bookings', link: '前往我的預約' };
  return <>
    <section className="camera-hero" aria-labelledby="camera-hero-heading">
      <div className="camera-hero-copy">
        <p className="camera-hero-types">相機・鏡頭・拍攝配件</p>
        <h1 id="camera-hero-heading">攝影器材租借</h1>
        <p>依拍攝需求挑選器材，查看每日租金、器材介紹與租借須知。</p>
        <div className="camera-hero-actions">
          <a className="primary" href="#equipment">瀏覽器材 <span aria-hidden="true">↗</span></a>
          <a className="camera-hero-notes" href="#rental-information">查看門市資訊與租借須知</a>
        </div>
      </div>
      {/* 首頁主要區塊讓訪客快速到器材列表，或定位到門市與租借資訊。
        兩個連結用網址的井字號部分切換頁面或跳到段落。 */}
      <figure className="equipment-photo">
        <img src={heroCamera} alt="Sony A7 IV" fetchPriority="high" />
      </figure>
    </section>
    {/* 首頁主視覺使用專案內的 Sony A7 IV 照片。
      替代文字標出型號，並讓瀏覽器優先載入主要圖片。 */}

    <section id="services" className="services rental-services" aria-labelledby="rental-services-heading">
      <h2 id="rental-services-heading">租借服務</h2>
      <div className="cards">
        <article className="service-card">
          <h3>器材目錄</h3>
          <p>可依名稱搜尋或依分類篩選，點開器材查看照片與租金。</p>
          <a className="service-link" href="#equipment">前往器材列表 <span aria-hidden="true">↗</span></a>
        </article>
        {/* 器材目錄卡片說明列表能用名稱或分類查找。
          卡片連結與首頁的「瀏覽器材」按鈕都會開同一份器材列表。 */}
        <article className="service-card">
          <h3>{records.title}</h3>
          <p>{records.text}</p>
          <a className="service-link" href={records.href}>{records.link} <span aria-hidden="true">↗</span></a>
        </article>
        <article className="service-card">
          <h3>個人帳戶</h3>
          <p>{access.overview ? '管理個人資料與帳號安全。' : '登入後管理個人資料與預約。'}</p>
          {accountLink
            ? <a className="service-link" href={accountLink}>前往個人帳戶 <span aria-hidden="true">↗</span></a>
            : <button type="button" onClick={() => onPending('帳號服務')}>帳號服務暫不可用</button>}
        </article>
      </div>
    </section>

    <StoreInformation />
    {/* StoreInformation 放在首頁服務區之後。
      點擊上方門市資訊連結時，頁面就會捲到這個區塊。 */}
    <section className="journey rental-journey" aria-labelledby="rental-journey-heading">
      <h2 id="rental-journey-heading">租借流程</h2>
      <ol>
        <li><span>瀏覽器材<small>查看照片、租金和介紹</small></span></li>
        <li><span>選擇時段<small>填寫預計取件和歸還時間</small></span></li>
        <li><span>確認預約<small>完成付款並查看預約進度</small></span></li>
      </ol>
    </section>
    {/* 租借流程區用簡短步驟說明如何從看器材進到選時段。
      讓第一次使用網站的人知道下一步要到哪裡操作。 */}
  </>;
}
