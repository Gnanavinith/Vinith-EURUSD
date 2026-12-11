export default function PrivacyPolicy() {
  return (
    <div className="min-h-screen bg-gray-50 py-12 px-4 sm:px-6 lg:px-8">
      <div className="max-w-3xl mx-auto bg-white p-8 border border-gray-200 shadow-sm">
        <h1 className="text-3xl font-bold text-gray-900 mb-6">Privacy Policy</h1>
        <p className="text-sm text-gray-500 mb-6">Last updated: December 11, 2026</p>

        <div className="space-y-4 text-gray-700 text-sm leading-relaxed">
          <p>
            Welcome to <strong>EUR/USD Signal Engine</strong>. In Phase 1 (Signal-Only Mode), this service analyzes read-only EUR/USD market data from Twelve Data and delivers educational trade signals via our dashboard and Telegram bot without executing any orders.
          </p>

          <h2 className="text-lg font-semibold text-gray-900 mt-4">1. Information We Collect</h2>
          <p>
            When you connect your Telegram chat with our bot, only your Telegram chat ID is stored to deliver EUR/USD signal alerts and daily summaries.
          </p>

          <h2 className="text-lg font-semibold text-gray-900 mt-4">2. Disclaimer</h2>
          <p>
            Educational signals. Not investment advice. Past performance does not guarantee future results.
          </p>
        </div>
      </div>
    </div>
  )
}
