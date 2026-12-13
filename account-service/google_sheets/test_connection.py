
from google_sheets.client import get_spreadsheet

def test_connection():
    try:
        spreadsheet = get_spreadsheet()

        print("Google Sheets 連線成功！")
        print("試算表名稱：", spreadsheet.title)

        print("\n目前存在的工作表：")

        for worksheet in spreadsheet.worksheets():
            print("-", worksheet.title)

    except Exception as error:
        print("Google Sheets 連線失敗！")
        print("錯誤原因：", repr(error))


if __name__ == "__main__":
    print("開始測試 Google Sheets 連線...")
    test_connection()
    print("測試程式執行結束。")
