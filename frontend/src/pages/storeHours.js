const openingHour = 11;
const closingHour = 19;

export const openingTime = `${openingHour}:00`;
export const closingTime = `${closingHour}:00`;

export const storeHours = `週二至週日 ${openingHour}:00–${closingHour}:00，週一公休`;
// 在這裡集中設定門市開始營業和打烊的時間。
// 門市資訊與租借表單共用這組資料，修改營業時間時可一起更新。

export function isStoreClosed(date) {
  // The date picker supplies a calendar date in Taiwan, regardless of the browser's zone.
  return new Date(`${date}T00:00:00Z`).getUTCDay() === 1;
}
// isStoreClosed 用日期選擇器傳入的日期判斷是否為週一。
// 用 UTC 的星期讀取固定的曆日期，避免瀏覽器時區把星期換到前一天。
