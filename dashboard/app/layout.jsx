import "./globals.css";
import Providers from "./providers";

export const metadata = {
  title: "Vibe Architecture",
  description: "Agentic architecture and home-design studio with reviewer and contractor handoff workflows."
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
