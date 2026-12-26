import { PhoneGate } from "@/components/phone";
import { AppShell } from "@/components/shell";
import { PHONE } from "@/lib/where";

export default function AppLayout({ children }: LayoutProps<"/">) {
  if (PHONE) return <PhoneGate><AppShell>{children}</AppShell></PhoneGate>;
  return <AppShell>{children}</AppShell>;
}
