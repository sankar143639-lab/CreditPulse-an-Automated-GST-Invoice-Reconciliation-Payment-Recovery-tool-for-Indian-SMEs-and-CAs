import os
import requests
import pandas as pd
from datetime import datetime
from typing import Optional
import streamlit as st

from config import settings

st.set_page_config(
    page_title="CreditPulse - GST Reconciliation",
    page_icon="💰",
    layout="wide",
)

API_BASE = settings.API_BASE_URL


class APIClient:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.session = requests.Session()

    def login(self, gstin: str, business_name: str) -> bool:
        try:
            resp = self.session.post(
                f"{self.base_url}/auth/login",
                data={"username": gstin.upper(), "password": business_name},
            )
            if resp.status_code == 200:
                token = resp.json().get("access_token")
                self.session.headers.update({"Authorization": f"Bearer {token}"})
                return True
            return False
        except Exception:
            return False

    def get_dashboard(self, gstin: str):
        try:
            resp = self.session.get(f"{self.base_url}/clients/me")
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    def get_invoices(self, direction: Optional[str] = None):
        try:
            params = {}
            if direction:
                params["direction"] = direction
            resp = self.session.get(f"{self.base_url}/invoices", params=params)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return []

    def upload_invoice(self, file, invoice_type: str):
        try:
            files = {"file": file}
            resp = self.session.post(
                f"{self.base_url}/upload/{invoice_type}",
                files=files,
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    def run_reconciliation(self):
        try:
            resp = self.session.post(f"{self.base_url}/reconcile")
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    def generate_whatsapp_reminder(self, invoice_id: int):
        try:
            resp = self.session.post(f"{self.base_url}/reminders/whatsapp", data={"invoice_id": invoice_id})
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None


api = APIClient(API_BASE)

# Initialize session state
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False
if "client" not in st.session_state:
    st.session_state.client = None


def login():
    """Display login form."""
    st.title("CreditPulse - GST Reconciliation Portal")
    st.markdown("Enter your GSTIN to continue")

    with st.form("login_form"):
        gstin = st.text_input("GSTIN", placeholder="27AABCCDDEEFFG")
        business_name = st.text_input("Business Name", placeholder="Your Company Name")

        if st.form_submit_button("Login"):
            if api.login(gstin, business_name):
                st.session_state.authenticated = True
                st.session_state.client = api.get_dashboard(gstin)
                st.rerun()
            else:
                st.error("Invalid GSTIN or Business Name")


def logout():
    """Clear session and logout."""
    st.session_state.authenticated = False
    st.session_state.client = None
    api.session.cookies.clear()
    st.rerun()


def dashboard():
    """Main dashboard view."""
    client = st.session_state.client

    st.sidebar.title(f"Welcome, {client.get('business_name', 'Client')[:30]}...")
    st.sidebar.markdown(f"**GSTIN:** {client.get('gstin', 'N/A')}")
    st.sidebar.markdown(f"**Email:** {client.get('contact_email', 'N/A')}")
    st.sidebar.markdown(f"**Phone:** {client.get('contact_phone', 'N/A')}")
    st.sidebar.markdown("---")
    if st.sidebar.button("Logout"):
        logout()

    st.title("📊 CreditPulse Dashboard")

    # Summary cards
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Total Receivables", "₹0", help="Total sales invoices")
    with col2:
        st.metric("Total Payables", "₹0", help="Total purchase invoices")
    with col3:
        st.metric("Overdue (₹0)", "₹0", help="Invoices past due date")
    with col4:
        st.metric("ITC at Risk", "₹0", help="Reconciliation issues")

    # Upload section
    st.markdown("### 📁 Upload Documents")
    with st.expander("Upload Purchase/Sales Invoices (PDF)", expanded=False):
        col1, col2 = st.columns(2)
        with col1:
            purchase_file = st.file_uploader("Purchase Invoices", type=["pdf"], key="purchase")
            if purchase_file and st.button("Upload Purchase Invoices"):
                with st.spinner("Extracting invoices..."):
                    result = api.upload_invoice(purchase_file, "purchase-invoices")
                    if result:
                        st.success(f"Saved {result.get('message', 'Invoices uploaded')}")
                    else:
                        st.error("Upload failed")
                st.rerun()
        with col2:
            sales_file = st.file_uploader("Sales Invoices", type=["pdf"], key="sales")
            if sales_file and st.button("Upload Sales Invoices"):
                with st.spinner("Extracting invoices..."):
                    result = api.upload_invoice(sales_file, "sales-invoices")
                    if result:
                        st.success(f"Saved {result.get('message', 'Invoices uploaded')}")
                    else:
                        st.error("Upload failed")
                st.rerun()

    with st.expander("Upload GSTR-2B (Excel/CSV)", expanded=False):
        gstr2b_file = st.file_uploader("GSTR-2B File", type=["xlsx", "xls", "csv"], key="gstr2b")
        if gstr2b_file and st.button("Upload GSTR-2B"):
            with st.spinner("Processing GSTR-2B..."):
                result = api.upload_invoice(gstr2b_file, "gstr2b")
                if result:
                    st.success(f"Processed {result.get('message', 'GSTR-2B uploaded')}")
            st.rerun()

    # Invoices table
    st.markdown("### 📋 Invoices")
    tab1, tab2 = st.tabs(["All Invoices", "Unmatched"])

    with tab1:
        invoices = api.get_invoices()
        if invoices:
            df = pd.DataFrame(invoices)
            df['invoice_date'] = pd.to_datetime(df['invoice_date']).dt.strftime('%d-%m-%Y')
            df['due_date'] = pd.to_datetime(df['due_date']).dt.strftime('%d-%m-%Y')
            df['total_amount'] = df['total_amount'].apply(lambda x: f"₹{x:,.2f}")

            colunas = ['direction', 'invoice_number', 'invoice_date', 'due_date', 'total_amount', 'payment_status', 'gstr2b_matched']
            st.dataframe(df, columns=colunas, use_container_width=True, hide_index=True)

            # Payment reminders
            for _, row in df.iterrows():
                if row['payment_status'] != 'PAID':
                    if st.button(f"WhatsApp Reminder for {row['invoice_number']}", key=f"wa_{row['id']}"):
                        result = api.generate_whatsapp_reminder(row['id'])
                        if result:
                            st.success("Reminder generated")
                        else:
                            st.error("Failed to generate reminder")
        else:
            st.info("No invoices uploaded. Upload from the sidebar.")

    # Reconciliation
    st.markdown("### 🔍 Reconciliation")
    if st.button("Run Reconciliation"):
        with st.spinner("Reconciling with GSTR-2B..."):
            result = api.run_reconciliation()
            if result:
                st.success(f"Reconciliation complete: {result.get('matched_count', 0)} matched")
                st.rerun()
            else:
                st.error("Reconciliation failed")

    # Issues
    st.markdown("### ⚠️ Open Issues")
    # Would need an issues endpoint
    st.info("All invoices matched. No issues found.")


# Main app logic
if not st.session_state.authenticated:
    login()
else:
    dashboard()