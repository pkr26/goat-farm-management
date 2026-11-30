"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { useState, type ReactNode } from "react";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";

import { AuthProvider } from "@/lib/auth-context";
import { LanguageProvider, type Language } from "@/lib/i18n";
import { DocumentTitleSync } from "@/components/document-title-sync";
import { ToastScopeFence } from "@/components/toast-scope-fence";

export function Providers({
  children,
  nonce,
  initialLanguage,
}: {
  children: ReactNode;
  nonce?: string;
  initialLanguage?: Language | null;
}) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      {/* nonce: next-themes' inline no-flash bootstrap must carry the
       * request's CSP nonce or the policy
       * blocks it. */}
      <ThemeProvider
        attribute="class"
        defaultTheme="system"
        enableSystem
        disableTransitionOnChange
        nonce={nonce}
      >
        <AuthProvider>
          <LanguageProvider initialLanguage={initialLanguage}>
            <DocumentTitleSync />
            <TooltipProvider>
              {children}
              {/* top-center: on phones the top-right corner is the least
               * visible spot (thumb reach + notch), and it stays out of the
               * way on desktop too. The toast hues come from the app's
               * status tokens through sonner's rich-colour variables (see
               * ui/sonner.tsx), not the library palette. */}
              <Toaster position="top-center" />
              <ToastScopeFence />
            </TooltipProvider>
          </LanguageProvider>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
