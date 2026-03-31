import "./globals.css";
import Providers from "./providers";

export const metadata = {
  title: "Conversational Contract Console",
  description: "Superadmin and contractor workflow dashboard for the WhatsApp agreement engine"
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
