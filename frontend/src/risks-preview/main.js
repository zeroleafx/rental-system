import React from 'react';
import {createRoot} from 'react-dom/client';
import {RiskWorkspace} from '../pages/risks/RiskManagementPage.js';
import {createPreviewClient,previewTransitions} from './fixtures.js';
import '../styles/risks.css';
const h=React.createElement;
const root=createRoot(document.getElementById('root'));
if(import.meta.env.DEV){root.render(h(React.Fragment,null,h('div',{className:'risks-workspace'},h('p',{className:'rk-warning',role:'note'},'開發預覽｜所有紀錄都是測試資料，僅保存在本頁記憶體；重新整理會重置，不會登入或寫入正式資料庫。'),h('a',{href:'/'},'← 返回原本網站')),h(RiskWorkspace,{client:createPreviewClient(),transitions:previewTransitions})));}else{root.render(h('p',null,'此預覽僅供 Vite 開發環境使用。'));}
