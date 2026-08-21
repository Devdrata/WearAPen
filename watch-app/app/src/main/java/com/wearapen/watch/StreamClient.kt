package com.wearapen.watch

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit

/**
 * Raw WebSocket-over-WiFi transport to the computer app. Chosen over the
 * Wear Data Layer API and over BLE GATT notify:
 *  - Data Layer API batches/queues MessageClient sends for reliability,
 *    which adds latency that matters when streaming at 50-100Hz.
 *  - BLE GATT notify works but is capped by the negotiated connection
 *    interval (commonly 7.5-30ms) and default ~20-byte MTU per notification,
 *    plus needs its own pairing/bonding flow.
 * A plain WebSocket keeps latency low and setup simple, and the LTE Galaxy
 * Watch 4 has WiFi. Swapping in a BLE transport later only touches this file.
 */
class StreamClient(private val onStateChange: (ConnectionState) -> Unit) {

    enum class ConnectionState { DISCONNECTED, CONNECTING, CONNECTED, FAILED }

    private val client = OkHttpClient.Builder()
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    private var webSocket: WebSocket? = null

    fun connect(url: String) {
        onStateChange(ConnectionState.CONNECTING)
        val request = Request.Builder().url(url).build()
        webSocket = client.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    onStateChange(ConnectionState.CONNECTED)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    onStateChange(ConnectionState.FAILED)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    onStateChange(ConnectionState.DISCONNECTED)
                }
            },
        )
    }

    /** Non-blocking: OkHttp queues the frame on its own writer thread. */
    fun send(sample: Sample) {
        webSocket?.send(sample.toJson())
    }

    fun disconnect() {
        webSocket?.close(1000, "session ended")
        webSocket = null
        onStateChange(ConnectionState.DISCONNECTED)
    }
}
