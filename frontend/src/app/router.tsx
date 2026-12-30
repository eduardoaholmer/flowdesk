import { Suspense, type ReactNode } from "react";
import { createBrowserRouter } from "react-router-dom";

import {
  BoardPage,
  DashboardPage,
  ForgotPasswordPage,
  GitHubCallbackPage,
  InvitationAcceptPage,
  IssueDetailPage,
  IssuesPage,
  LabelsPage,
  OAuthCallbackPage,
  PrivacyPolicyPage,
  ProjectDetailPage,
  ProjectsPage,
  ResetPasswordPage,
  TermsOfServicePage,
  WorkspaceSettingsPage,
} from "@/app/lazyPages";
import { AppLayout } from "@/shared/components/layout/AppLayout";
import { RequireAuth } from "@/shared/components/RequireAuth";
import { PageSkeleton } from "@/shared/components/skeletons/PageSkeleton";
import { routePatterns } from "@/shared/lib/routes";
import { DemoPage } from "@/pages/DemoPage";
import { HomePage } from "@/pages/HomePage";
import { LoginPage } from "@/pages/LoginPage";
import { NotFoundPage } from "@/pages/NotFoundPage";

/** HomePage/LoginPage/NotFoundPage ficam fora do lazy — pequenas e sempre necessárias cedo. */
function withPageSuspense(element: ReactNode) {
  return <Suspense fallback={<PageSkeleton />}>{element}</Suspense>;
}

export const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  { path: routePatterns.demo, element: <DemoPage /> },
  { path: "/oauth/callback", element: withPageSuspense(<OAuthCallbackPage />) },
  {
    path: routePatterns.githubCallback,
    element: withPageSuspense(<GitHubCallbackPage />),
  },
  { path: "/privacy", element: withPageSuspense(<PrivacyPolicyPage />) },
  { path: "/terms", element: withPageSuspense(<TermsOfServicePage />) },
  { path: "/forgot-password", element: withPageSuspense(<ForgotPasswordPage />) },
  { path: routePatterns.resetPassword, element: withPageSuspense(<ResetPasswordPage />) },
  {
    // Fora de `RequireAuth` deliberadamente (Sprint 21.1, M7): a própria página
    // decide o que renderizar a partir do `accessToken` (formulário de criar
    // conta + aceitar em uma tela só para quem está deslogada, confirmação
    // simples para quem já tem sessão) — um redirect para `/login` aqui
    // impediria a pessoa deslogada de sequer ver o convite.
    path: routePatterns.invitationAccept,
    element: withPageSuspense(<InvitationAcceptPage />),
  },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppLayout />,
        children: [
          { index: true, path: "/", element: <HomePage /> },
          { path: routePatterns.workspaceHome, element: withPageSuspense(<DashboardPage />) },
          { path: routePatterns.projects, element: withPageSuspense(<ProjectsPage />) },
          {
            path: routePatterns.projectDetail,
            element: withPageSuspense(<ProjectDetailPage />),
          },
          { path: routePatterns.issues, element: withPageSuspense(<IssuesPage />) },
          { path: routePatterns.issueDetail, element: withPageSuspense(<IssueDetailPage />) },
          { path: routePatterns.board, element: withPageSuspense(<BoardPage />) },
          { path: routePatterns.labels, element: withPageSuspense(<LabelsPage />) },
          { path: routePatterns.settings, element: withPageSuspense(<WorkspaceSettingsPage />) },
        ],
      },
    ],
  },
  { path: "*", element: <NotFoundPage /> },
]);
