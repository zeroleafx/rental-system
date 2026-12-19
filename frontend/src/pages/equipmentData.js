import { useEffect, useState } from 'react';

export const formatRate = new Intl.NumberFormat('zh-TW');
// 統一用台灣地區的數字格式顯示租金。
// 列表與詳情可以共用同一個格式化工具，金額的千分位顯示會一致。

export function useEquipment(equipmentId) {
  const [result, setResult] = useState({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  // result 保存目前載入狀態，以及查到的器材或列表。
  // attempt 是重試計數，按重試後會讓下面的查詢重新執行。

  useEffect(() => {
    const controller = new AbortController();
    const timeout = setTimeout(() => {
      controller.abort();
      setResult({ status: 'error' });
    }, 8000);
    const path = equipmentId ? `/${encodeURIComponent(equipmentId)}` : '';
    // 有傳入器材編號時查單件詳情，留空時查整份列表。
    // 請求超過八秒就中止，並讓畫面顯示載入失敗。

    async function loadEquipment() {
      try {
        const response = await fetch(`/api/v1/equipment${path}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (equipmentId && [404, 422].includes(response.status)) {
          setResult({ status: 'missing' });
          return;
        }
        if (!response.ok) throw new Error('Equipment request failed');
        // 詳情查詢收到 404 或 422 時，畫面會顯示找不到器材。
        // 其他 HTTP 錯誤會交給下方的錯誤處理，讓使用者有機會重試。

        const data = await response.json();
        if (controller.signal.aborted) return;
        if (equipmentId && data?.equipment_id != null) {
          setResult({ status: 'ready', item: data });
        } else if (!equipmentId && Array.isArray(data)) {
          setResult({ status: 'ready', items: data });
        } else {
          setResult({ status: 'error' });
        }
        // 詳情回應應是一筆有器材編號的資料，列表回應則應為陣列。
        // 確認格式後才更新畫面，已中止的請求也會略過。
      } catch {
        if (!controller.signal.aborted) setResult({ status: 'error' });
      } finally {
        clearTimeout(timeout);
      }
    }
    // loadEquipment 負責送出請求並把回應轉成畫面能使用的狀態。
    // 成功或失敗都會清掉逾時計時器。

    loadEquipment();
    return () => {
      clearTimeout(timeout);
      controller.abort();
    };
  }, [attempt, equipmentId]);
  // 器材編號改變或使用者按重試時會重新載入。
  // 離開頁面或發起下一次查詢時，清除計時器並中止上一個請求。

  function retry() {
    setResult({ status: 'loading' });
    setAttempt(previous => previous + 1);
  }
  // retry 先把畫面切回載入中，再更新重試次數。
  // 實際的網路請求仍由上方的 useEffect 統一發送。

  return { result, retry };
}
// useEquipment 提供器材列表與詳情共用的讀取流程。
// 兩個頁面都能用回傳的 result 和 retry 顯示狀態與重試按鈕。
