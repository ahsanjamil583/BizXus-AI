import { BusinessFeatureRoute } from "../components/common/BusinessFeatureRoute.jsx";
import { lazy } from "react";
import { createBrowserRouter, Navigate } from "react-router-dom";

import { AdminLayout } from "../components/layout/AdminLayout.jsx";
import { BusinessProtectedRoute, CashierProtectedRoute, CustomerProtectedRoute } from "../components/common/ProtectedRoute.jsx";
import { CashierLayout } from "../components/layout/CashierLayout.jsx";
import { CustomerLayout } from "../components/layout/CustomerLayout.jsx";
import { DashboardLayout } from "../components/layout/DashboardLayout.jsx";
import { MarketingLayout } from "../components/layout/MarketingLayout.jsx";
import { PlaceholderPage } from "../components/common/PlaceholderPage.jsx";
import { NotFoundPage } from "../components/common/NotFoundPage.jsx";

// Every page is code-split so the first paint no longer downloads the whole app.
// Layouts and guards above stay eager because they render immediately.
const AdminCategoriesPage = lazy(() => import("../features/admin/AdminCategoriesPage.jsx").then((m) => ({ default: m.AdminCategoriesPage })));
const AdminModulesPage = lazy(() => import("../features/admin/AdminModulesPage.jsx").then((m) => ({ default: m.AdminModulesPage })));
const AdminOverviewPage = lazy(() => import("../features/admin/AdminOverviewPage.jsx").then((m) => ({ default: m.AdminOverviewPage })));
const AdminAiModelsPage = lazy(() => import("../features/admin/AdminAiModelsPage.jsx").then((m) => ({ default: m.AdminAiModelsPage })));
const AdminPaymentsPage = lazy(() => import("../features/admin/AdminPaymentsPage.jsx").then((m) => ({ default: m.AdminPaymentsPage })));
const AdminReportsPage = lazy(() => import("../features/admin/AdminReportsPage.jsx").then((m) => ({ default: m.AdminReportsPage })));
const AdminTenantsPage = lazy(() => import("../features/admin/AdminTenantsPage.jsx").then((m) => ({ default: m.AdminTenantsPage })));
const AdminUsersPage = lazy(() => import("../features/admin/AdminUsersPage.jsx").then((m) => ({ default: m.AdminUsersPage })));
const BusinessLogin = lazy(() => import("../features/auth/BusinessLogin.jsx").then((m) => ({ default: m.BusinessLogin })));
const BusinessRegister = lazy(() => import("../features/auth/BusinessRegister.jsx").then((m) => ({ default: m.BusinessRegister })));
const ForcedPasswordResetPage = lazy(() => import("../features/auth/ForcedPasswordResetPage.jsx").then((m) => ({ default: m.ForcedPasswordResetPage })));
const PhonePasswordResetPage = lazy(() => import("../features/auth/PhonePasswordResetPage.jsx").then((m) => ({ default: m.PhonePasswordResetPage })));
const CashierDashboard = lazy(() => import("../features/cashier/CashierDashboard.jsx").then((m) => ({ default: m.CashierDashboard })));
const CashierNewOrderPage = lazy(() => import("../features/cashier/CashierNewOrderPage.jsx").then((m) => ({ default: m.CashierNewOrderPage })));
const CashierOrdersPage = lazy(() => import("../features/cashier/CashierOrdersPage.jsx").then((m) => ({ default: m.CashierOrdersPage })));
const CashierCodCollectionsPage = lazy(() => import("../features/cashier/CashierCodCollectionsPage.jsx").then((m) => ({ default: m.CashierCodCollectionsPage })));
const CashierReceiptPage = lazy(() => import("../features/cashier/CashierReceiptPage.jsx").then((m) => ({ default: m.CashierReceiptPage })));
const CashiersPage = lazy(() => import("../features/cashiers/CashiersPage.jsx").then((m) => ({ default: m.CashiersPage })));
const OrderImportPage = lazy(() => import("../features/dashboard/OrderImportPage.jsx").then((m) => ({ default: m.OrderImportPage })));
const CustomerLogin = lazy(() => import("../features/customer/CustomerLogin.jsx").then((m) => ({ default: m.CustomerLogin })));
const CustomerBusinessItemPage = lazy(() => import("../features/customer/CustomerBusinessItemPage.jsx").then((m) => ({ default: m.CustomerBusinessItemPage })));
const CustomerMarketplaceChatPage = lazy(() => import("../features/customer/CustomerMarketplaceChatPage.jsx").then((m) => ({ default: m.CustomerMarketplaceChatPage })));
const CustomerBusinessChatPage = lazy(() => import("../features/customer/CustomerBusinessChatPage.jsx").then((m) => ({ default: m.CustomerBusinessChatPage })));
const CustomerBusinessPage = lazy(() => import("../features/customer/CustomerBusinessPage.jsx").then((m) => ({ default: m.CustomerBusinessPage })));
const CustomerCartPage = lazy(() => import("../features/customer/CustomerCartPage.jsx").then((m) => ({ default: m.CustomerCartPage })));
const CustomerMarketplace = lazy(() => import("../features/customer/CustomerMarketplace.jsx").then((m) => ({ default: m.CustomerMarketplace })));
const CustomerNotificationsPage = lazy(() => import("../features/customer/CustomerNotificationsPage.jsx").then((m) => ({ default: m.CustomerNotificationsPage })));
const CustomerOrderDetailPage = lazy(() => import("../features/customer/CustomerOrderDetailPage.jsx").then((m) => ({ default: m.CustomerOrderDetailPage })));
const CustomerOrdersPage = lazy(() => import("../features/customer/CustomerOrdersPage.jsx").then((m) => ({ default: m.CustomerOrdersPage })));
const CustomerProfileSettings = lazy(() => import("../features/customer/CustomerProfileSettings.jsx").then((m) => ({ default: m.CustomerProfileSettings })));
const CustomerRegister = lazy(() => import("../features/customer/CustomerRegister.jsx").then((m) => ({ default: m.CustomerRegister })));
const CustomerProfilePage = lazy(() => import("../features/customers/CustomerProfilePage.jsx").then((m) => ({ default: m.CustomerProfilePage })));
const CustomersPage = lazy(() => import("../features/customers/CustomersPage.jsx").then((m) => ({ default: m.CustomersPage })));
const CustomFieldsPage = lazy(() => import("../features/custom-fields/CustomFieldsPage.jsx").then((m) => ({ default: m.CustomFieldsPage })));
const AnalyticsPage = lazy(() => import("../features/dashboard/AnalyticsPage.jsx").then((m) => ({ default: m.AnalyticsPage })));
const AIConversationsPage = lazy(() => import("../features/dashboard/AIConversationsPage.jsx").then((m) => ({ default: m.AIConversationsPage })));
const AgentToolsPage = lazy(() => import("../features/dashboard/AgentToolsPage.jsx").then((m) => ({ default: m.AgentToolsPage })));
const DashboardHome = lazy(() => import("../features/dashboard/DashboardHome.jsx").then((m) => ({ default: m.DashboardHome })));
const DeploymentReadinessPage = lazy(() => import("../features/dashboard/DeploymentReadinessPage.jsx").then((m) => ({ default: m.DeploymentReadinessPage })));
const FinalQAPage = lazy(() => import("../features/dashboard/FinalQAPage.jsx").then((m) => ({ default: m.FinalQAPage })));
const NotificationsPage = lazy(() => import("../features/dashboard/NotificationsPage.jsx").then((m) => ({ default: m.NotificationsPage })));
const OwnerAgentPage = lazy(() => import("../features/dashboard/OwnerAgentPage.jsx").then((m) => ({ default: m.OwnerAgentPage })));
const PaymentsPage = lazy(() => import("../features/dashboard/PaymentsPage.jsx").then((m) => ({ default: m.PaymentsPage })));
const ReportsPage = lazy(() => import("../features/dashboard/ReportsPage.jsx").then((m) => ({ default: m.ReportsPage })));
const SubmissionCenterPage = lazy(() => import("../features/dashboard/SubmissionCenterPage.jsx").then((m) => ({ default: m.SubmissionCenterPage })));
const KnowledgeBasePage = lazy(() => import("../features/dashboard/KnowledgeBasePage.jsx").then((m) => ({ default: m.KnowledgeBasePage })));
const LaunchWizardPage = lazy(() => import("../features/dashboard/LaunchWizardPage.jsx").then((m) => ({ default: m.LaunchWizardPage })));
const TransactionsPage = lazy(() => import("../features/dashboard/TransactionsPage.jsx").then((m) => ({ default: m.TransactionsPage })));
const WhatsAppAgentPage = lazy(() => import("../features/dashboard/WhatsAppAgentPage.jsx").then((m) => ({ default: m.WhatsAppAgentPage })));
const ItemDetailPage = lazy(() => import("../features/items/ItemDetailPage.jsx").then((m) => ({ default: m.ItemDetailPage })));
const ItemImportPage = lazy(() => import("../features/items/ItemImportPage.jsx").then((m) => ({ default: m.ItemImportPage })));
const ItemsPage = lazy(() => import("../features/items/ItemsPage.jsx").then((m) => ({ default: m.ItemsPage })));
const ModuleMarketplace = lazy(() => import("../features/modules/ModuleMarketplace.jsx").then((m) => ({ default: m.ModuleMarketplace })));
const LandingPage = lazy(() => import("../features/public/LandingPage.jsx").then((m) => ({ default: m.LandingPage })));
const PublicBusinessPage = lazy(() => import("../features/public/PublicBusinessPage.jsx").then((m) => ({ default: m.PublicBusinessPage })));
const PublicBusinessAboutPage = lazy(() => import("../features/public/PublicBusinessAboutPage.jsx").then((m) => ({ default: m.PublicBusinessAboutPage })));
const PublicBusinessChatPage = lazy(() => import("../features/public/PublicBusinessChatPage.jsx").then((m) => ({ default: m.PublicBusinessChatPage })));
const PublicBusinessCatalogPage = lazy(() => import("../features/public/PublicBusinessCatalogPage.jsx").then((m) => ({ default: m.PublicBusinessCatalogPage })));
const PublicBusinessContactPage = lazy(() => import("../features/public/PublicBusinessContactPage.jsx").then((m) => ({ default: m.PublicBusinessContactPage })));
const PublicItemPage = lazy(() => import("../features/public/PublicItemPage.jsx").then((m) => ({ default: m.PublicItemPage })));
const PublicBusinessRequestPage = lazy(() => import("../features/public/PublicBusinessRequestPage.jsx").then((m) => ({ default: m.PublicBusinessRequestPage })));
const PublicWebsiteSettings = lazy(() => import("../features/public-website/PublicWebsiteSettings.jsx").then((m) => ({ default: m.PublicWebsiteSettings })));
const BusinessProfile = lazy(() => import("../features/tenants/BusinessProfile.jsx").then((m) => ({ default: m.BusinessProfile })));
const PersonalProfilePage = lazy(() => import("../features/account/PersonalProfileForm.jsx").then((m) => ({ default: m.PersonalProfilePage })));
const StorefrontPreviewLayout = lazy(() => import("../features/public/StorefrontPreview.jsx").then((m) => ({ default: m.StorefrontPreviewLayout })));
const StorefrontPreviewActionPage = lazy(() => import("../features/public/StorefrontPreview.jsx").then((m) => ({ default: m.StorefrontPreviewActionPage })));

export const router = createBrowserRouter([
  { path: "/login", element: <BusinessLogin /> },
  { path: "/register", element: <BusinessRegister /> },
  { path: "/forgot-password", element: <PhonePasswordResetPage /> },
  { path: "/update-password", element: <ForcedPasswordResetPage /> },
  { path: "/customer/login", element: <CustomerLogin /> },
  { path: "/customer/register", element: <CustomerRegister /> },
  { path: "/customer/forgot-password", element: <PhonePasswordResetPage customer /> },
  { path: "/customer/update-password", element: <ForcedPasswordResetPage customer /> },
  {
    path: "/preview/businesses/:tenantSlug",
    element: <StorefrontPreviewLayout />,
    children: [
      { index: true, element: <PublicBusinessPage /> },
      { path: "items", element: <PublicBusinessCatalogPage /> },
      { path: "services", element: <PublicBusinessCatalogPage /> },
      { path: "items/:itemId", element: <PublicItemPage /> },
      { path: "about", element: <PublicBusinessAboutPage /> },
      { path: "contact", element: <PublicBusinessContactPage /> },
      { path: "request", element: <StorefrontPreviewActionPage /> },
      { path: "chat", element: <StorefrontPreviewActionPage /> },
    ],
  },
  {
    element: <MarketingLayout />,
    children: [
      {
        path: "/",
        element: <LandingPage />,
      },
    ],
  },
  {
    path: "/businesses/:tenantSlug",
    element: <PublicBusinessPage />,
  },
  {
    path: "/businesses/:tenantSlug/items",
    element: <PublicBusinessCatalogPage />,
  },
  {
    path: "/businesses/:tenantSlug/services",
    element: <PublicBusinessCatalogPage />,
  },
  {
    path: "/businesses/:tenantSlug/about",
    element: <PublicBusinessAboutPage />,
  },
  {
    path: "/businesses/:tenantSlug/contact",
    element: <PublicBusinessContactPage />,
  },
  {
    path: "/businesses/:tenantSlug/request",
    element: <PublicBusinessRequestPage />,
  },
  {
    path: "/businesses/:tenantSlug/items/:itemId",
    element: <PublicItemPage />,
  },
  {
    path: "/businesses/:tenantSlug/chat",
    element: <PublicBusinessChatPage />,
  },
  {
    path: "/cashier",
    element: <CashierProtectedRoute />,
    children: [
      {
        element: <CashierLayout />,
        children: [
          { index: true, element: <CashierDashboard /> },
          { path: "orders", element: <CashierOrdersPage /> },
          { path: "cod-collections", element: <CashierCodCollectionsPage /> },
          { path: "orders/new", element: <CashierNewOrderPage /> },
          { path: "receipts", element: <CashierOrdersPage receiptsMode /> },
          { path: "receipts/:receiptToken", element: <CashierReceiptPage /> },
        ],
      },
    ],
  },
  {
    path: "/customer",
    element: <CustomerProtectedRoute />,
    children: [
      {
        element: <CustomerLayout />,
        children: [
          { index: true, element: <Navigate to="/customer/marketplace" replace /> },
          { path: "marketplace", element: <CustomerMarketplace /> },
          { path: "chat", element: <CustomerMarketplaceChatPage /> },
          {
            path: "businesses/:tenantSlug",
            element: <CustomerBusinessPage />,
          },
          {
            path: "businesses/:tenantSlug/items",
            element: <CustomerBusinessPage />,
          },
          {
            path: "businesses/:tenantSlug/items/:itemId",
            element: <CustomerBusinessItemPage />,
          },
          {
            path: "businesses/:tenantSlug/chat",
            element: <CustomerBusinessChatPage />,
          },
          { path: "cart", element: <CustomerCartPage /> },
          { path: "orders", element: <CustomerOrdersPage /> },
          { path: "orders/:orderId", element: <CustomerOrderDetailPage /> },
          { path: "profile", element: <CustomerProfileSettings /> },
          { path: "notifications", element: <CustomerNotificationsPage /> },
        ],
      },
    ],
  },
  {
    path: "/dashboard",
    element: <BusinessProtectedRoute />,
    children: [
      {
        element: <DashboardLayout />,
        children: [
          { index: true, element: <DashboardHome /> },
          { path: "business", element: <BusinessProfile /> },
          { path: "profile", element: <PersonalProfilePage /> },
          { path: "launch-wizard", element: <LaunchWizardPage /> },
          { path: "modules", element: <ModuleMarketplace /> },
          { path: "custom-fields", element: <CustomFieldsPage /> },
          { path: "transactions", element: <TransactionsPage /> },
          { path: "orders/import", element: <BusinessFeatureRoute code="cashier"><OrderImportPage /></BusinessFeatureRoute> },
          { path: "cashiers", element: <CashiersPage /> },
          { path: "customers", element: <BusinessFeatureRoute code="customers"><CustomersPage /></BusinessFeatureRoute> },
          { path: "customers/:customerId", element: <BusinessFeatureRoute code="customers"><CustomerProfilePage /></BusinessFeatureRoute> },
          { path: "items", element: <BusinessFeatureRoute code="items"><ItemsPage /></BusinessFeatureRoute> },
          { path: "items/import", element: <BusinessFeatureRoute code="items"><ItemImportPage /></BusinessFeatureRoute> },
          { path: "items/:itemId", element: <BusinessFeatureRoute code="items"><ItemDetailPage /></BusinessFeatureRoute> },
          { path: "public-website", element: <BusinessFeatureRoute code="website_builder"><PublicWebsiteSettings /></BusinessFeatureRoute> },
          { path: "analytics", element: <BusinessFeatureRoute code="analytics"><AnalyticsPage /></BusinessFeatureRoute> },
          { path: "ai-conversations", element: <BusinessFeatureRoute code="ai_chat"><AIConversationsPage /></BusinessFeatureRoute> },
          { path: "knowledge-base", element: <BusinessFeatureRoute code="ai_chat"><KnowledgeBasePage /></BusinessFeatureRoute> },
          { path: "agent-tools", element: <BusinessFeatureRoute code="ai_chat"><AgentToolsPage /></BusinessFeatureRoute> },
          { path: "owner-agent", element: <BusinessFeatureRoute code="owner_agent"><OwnerAgentPage /></BusinessFeatureRoute> },
          { path: "whatsapp-agent", element: <BusinessFeatureRoute code="whatsapp_agent"><WhatsAppAgentPage /></BusinessFeatureRoute> },
          { path: "payments", element: <BusinessFeatureRoute code="payments"><PaymentsPage /></BusinessFeatureRoute> },
          { path: "reports", element: <BusinessFeatureRoute code="reports"><ReportsPage /></BusinessFeatureRoute> },
          { path: "notifications", element: <BusinessFeatureRoute code="notifications"><NotificationsPage /></BusinessFeatureRoute> },
          { path: "deployment-readiness", element: <DeploymentReadinessPage /> },
          { path: "final-qa", element: <FinalQAPage /> },
          { path: "submission-center", element: <SubmissionCenterPage /> },
        ],
      },
    ],
  },
  {
    path: "/admin",
    element: <BusinessProtectedRoute adminOnly />,
    children: [
      {
        element: <AdminLayout />,
        children: [
          { index: true, element: <AdminOverviewPage /> },
          { path: "profile", element: <PersonalProfilePage /> },
          { path: "users", element: <AdminUsersPage /> },
          { path: "tenants", element: <AdminTenantsPage /> },
          { path: "business-categories", element: <AdminCategoriesPage /> },
          { path: "modules", element: <AdminModulesPage /> },
          { path: "payments", element: <AdminPaymentsPage /> },
          { path: "ai-models", element: <AdminAiModelsPage /> },
          { path: "reports", element: <AdminReportsPage /> },
          { path: "notifications", element: <PlaceholderPage title="Notifications" area="Admin" /> },
        ],
      },
    ],
  },
  { path: "*", element: <NotFoundPage /> },
]);
