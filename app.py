import time
import json
import hashlib
import requests
import pandas as pd
import streamlit as st
from datetime import datetime, date, time as dtime, timedelta


st.set_page_config(
    page_title="Temu Order Dashboard",
    layout="wide",
)


# =========================
# 读取密钥配置
# =========================

APP_KEY = st.secrets.get("APP_KEY", "")
APP_SECRET = st.secrets.get("APP_SECRET", "")
ACCESS_TOKEN = st.secrets.get("ACCESS_TOKEN", "")

DASHBOARD_USER = st.secrets.get("DASHBOARD_USER", "temu_test@lomsir.com")
DASHBOARD_PASSWORD = st.secrets.get("DASHBOARD_PASSWORD", "Test@2026temu")

# 你现在是 partner-us / openapi-b-us，所以优先用 US
API_HOST = "https://openapi-b-us.temu.com/openapi/router"


# =========================
# 简单登录页
# =========================

def login_page():
    st.title("Temu Order Dashboard")
    st.caption("Testing account is provided for Temu review only.")

    username = st.text_input("Account")
    password = st.text_input("Password", type="password")

    if st.button("Login", type="primary"):
        if username == DASHBOARD_USER and password == DASHBOARD_PASSWORD:
            st.session_state["logged_in"] = True
            st.rerun()
        else:
            st.error("Invalid account or password.")


if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False

if not st.session_state["logged_in"]:
    login_page()
    st.stop()


# =========================
# Temu 签名与接口调用
# =========================

def normalize_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def generate_sign(params: dict, app_secret: str) -> str:
    sign_params = {
        k: v for k, v in params.items()
        if k != "sign" and v is not None
    }

    sorted_items = sorted(sign_params.items(), key=lambda x: x[0])

    raw_string = ""
    for key, value in sorted_items:
        raw_string += key + normalize_value(value)

    sign_string = app_secret + raw_string + app_secret
    return hashlib.md5(sign_string.encode("utf-8")).hexdigest().upper()


def call_temu_api(api_type: str, business_params: dict) -> dict:
    common_params = {
        "type": api_type,
        "app_key": APP_KEY,
        "access_token": ACCESS_TOKEN,
        "timestamp": str(int(time.time())),
    }

    params = {**common_params, **business_params}
    params["sign"] = generate_sign(params, APP_SECRET)

    response = requests.post(
        API_HOST,
        json=params,
        headers={"Content-Type": "application/json"},
        timeout=30,
    )

    try:
        return response.json()
    except Exception:
        return {
            "success": False,
            "error": "Response is not JSON",
            "http_status": response.status_code,
            "raw_text": response.text,
        }


def to_unix_seconds(dt: datetime) -> int:
    return int(dt.timestamp())


def parse_unix_time(value):
    if value in [None, "", 0]:
        return ""

    try:
        value = int(value)
        if value > 10_000_000_000:
            value = value / 1000
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return value


def flatten_order_list(api_result: dict) -> pd.DataFrame:
    rows = []

    result = api_result.get("result", {})
    page_items = result.get("pageItems", [])

    for item in page_items:
        parent = item.get("parentOrderMap", {}) or {}
        order_list = item.get("orderList", []) or []

        for order in order_list:
            rows.append({
                "Parent Order SN": parent.get("parentOrderSn"),
                "Order SN": order.get("orderSn"),
                "Site ID": parent.get("siteId"),
                "Region ID": parent.get("regionId"),
                "Goods ID": order.get("goodsId"),
                "SKU ID": order.get("skuId"),
                "Goods Name": order.get("goodsName"),
                "Spec": order.get("spec"),
                "Quantity": order.get("quantity"),
                "Parent Status": parent.get("parentOrderStatus"),
                "Order Status": order.get("orderStatus"),
                "Fulfillment Type": order.get("fulfillmentType"),
                "Payment Type": order.get("orderPaymentType"),
                "Order Time": parse_unix_time(parent.get("parentOrderTime")),
                "Confirm Time": parse_unix_time(parent.get("parentConfirmTime")),
                "Expected Ship Latest Time": parse_unix_time(parent.get("expectShipLatestTime")),
                "Update Time": parse_unix_time(parent.get("updateTime")),
            })

    return pd.DataFrame(rows)


def fetch_orders(start_date: date, end_date: date, sku_id: str, page_size: int, max_pages: int):
    start_dt = datetime.combine(start_date, dtime.min)
    end_dt = datetime.combine(end_date, dtime.max)

    all_dfs = []
    raw_results = []

    for page in range(1, max_pages + 1):
        business_params = {
            "pageNumber": page,
            "pageSize": page_size,
            "createAfter": to_unix_seconds(start_dt),
            "createBefore": to_unix_seconds(end_dt),
        }

        if sku_id.strip():
            business_params["skuId"] = int(sku_id.strip())

        api_result = call_temu_api("bg.order.list.v2.get", business_params)
        raw_results.append(api_result)

        df = flatten_order_list(api_result)

        if df.empty:
            break

        all_dfs.append(df)

        total_num = api_result.get("result", {}).get("totalItemNum")
        if total_num:
            current_count = len(pd.concat(all_dfs, ignore_index=True))
            if current_count >= int(total_num):
                break

    if not all_dfs:
        return pd.DataFrame(), raw_results

    return pd.concat(all_dfs, ignore_index=True), raw_results


# =========================
# Dashboard 页面
# =========================

st.title("Temu Semi-Managed Order Dashboard")

st.caption(
    "This dashboard is used to query Temu semi-managed order data through Temu OpenAPI."
)

with st.sidebar:
    st.header("Filters")

    today = date.today()
    default_start = today - timedelta(days=7)

    start_date = st.date_input("Start Date", default_start)
    end_date = st.date_input("End Date", today)
    sku_id = st.text_input("SKU ID Optional", "")

    page_size = st.selectbox("Page Size", [10, 20, 50, 100], index=1)
    max_pages = st.number_input("Max Pages", min_value=1, max_value=100, value=5)

    st.divider()

    st.subheader("API Status")
    st.write("APP_KEY:", "Configured" if APP_KEY else "Missing")
    st.write("APP_SECRET:", "Configured" if APP_SECRET else "Missing")
    st.write("ACCESS_TOKEN:", "Configured" if ACCESS_TOKEN else "Missing")
    st.write("API_HOST:", API_HOST)

    if st.button("Logout"):
        st.session_state["logged_in"] = False
        st.rerun()

    run_button = st.button("Fetch Orders", type="primary")


if run_button:
    if not APP_KEY or not APP_SECRET or not ACCESS_TOKEN:
        st.error("API credentials are missing. Please configure Streamlit Secrets first.")
        st.stop()

    if start_date > end_date:
        st.error("Start date cannot be later than end date.")
        st.stop()

    with st.spinner("Fetching orders from Temu OpenAPI..."):
        df_orders, raw_results = fetch_orders(
            start_date=start_date,
            end_date=end_date,
            sku_id=sku_id,
            page_size=page_size,
            max_pages=max_pages,
        )

    if df_orders.empty:
        st.warning("No order data returned. Please check API permission, token, time range, or API region.")

        with st.expander("Raw API Response"):
            st.json(raw_results[-1] if raw_results else {})
    else:
        st.success(f"Fetched {len(df_orders)} order rows.")

        col1, col2, col3, col4 = st.columns(4)

        total_parent_orders = df_orders["Parent Order SN"].nunique()
        total_orders = df_orders["Order SN"].nunique()
        total_qty = pd.to_numeric(df_orders["Quantity"], errors="coerce").fillna(0).sum()
        total_sku = df_orders["SKU ID"].nunique()

        col1.metric("Parent Orders", total_parent_orders)
        col2.metric("Orders", total_orders)
        col3.metric("Units", int(total_qty))
        col4.metric("SKUs", total_sku)

        st.subheader("Order Details")
        st.dataframe(df_orders, use_container_width=True)

        st.subheader("SKU Summary")
        sku_summary = (
            df_orders.groupby(["SKU ID", "Goods Name"], dropna=False)
            .agg(
                Orders=("Order SN", "nunique"),
                Units=("Quantity", "sum"),
            )
            .reset_index()
            .sort_values("Units", ascending=False)
        )
        st.dataframe(sku_summary, use_container_width=True)

        csv = df_orders.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="Download CSV",
            data=csv,
            file_name=f"temu_orders_{start_date}_{end_date}.csv",
            mime="text/csv",
        )

        with st.expander("Raw API Response"):
            st.json(raw_results[-1] if raw_results else {})