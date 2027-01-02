package org.nexusos.mobile

import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.util.UUID

/**
 * Tier-3 Offline Command Fallback over Bluetooth Classic RFCOMM (paired devices only).
 * Strictly capped to < 4 KB JSON payloads (status, open app, emergency stop).
 */
@CapacitorPlugin(name = "BluetoothBridge")
class BluetoothBridgePlugin : Plugin() {
    companion object {
        // Standard custom UUID matched by optional Windows RFCOMM tray listener
        val NEXUS_RFCOMM_UUID: UUID = UUID.fromString("8f4e9b2a-3c1d-4e7a-9b2f-5c6d7e8f9a01")
        const val MAX_CMD_BYTES = 4096
    }

    @PluginMethod
    fun listPaired(call: PluginCall) {
        val adapter = BluetoothAdapter.getDefaultAdapter()
        if (adapter == null || !adapter.isEnabled) {
            call.resolve(JSObject().put("ok", false).put("devices", JSArray()).put("reason", "bluetooth_disabled"))
            return
        }
        try {
            val arr = JSArray()
            for (d: BluetoothDevice in adapter.bondedDevices) {
                arr.put(JSObject().put("name", d.name ?: "Unknown").put("address", d.address))
            }
            call.resolve(JSObject().put("ok", true).put("devices", arr))
        } catch (e: SecurityException) {
            call.reject("Bluetooth CONNECT permission required: ${e.message}")
        }
    }

    @PluginMethod
    fun sendCommand(call: PluginCall) {
        val address = (call.getString("address", "") ?: "").trim()
        val payload = (call.getString("payload", "") ?: "").trim()
        val bytes = payload.toByteArray(Charsets.UTF_8)
        if (address.isEmpty() || bytes.isEmpty() || bytes.size > MAX_CMD_BYTES) {
            call.reject("Invalid Bluetooth address or payload exceeds $MAX_CMD_BYTES bytes.")
            return
        }
        val adapter = BluetoothAdapter.getDefaultAdapter() ?: run {
            call.reject("Bluetooth unavailable.")
            return
        }
        try {
            val device = adapter.getRemoteDevice(address)
            device.createRfcommSocketToServiceRecord(NEXUS_RFCOMM_UUID).use { socket ->
                adapter.cancelDiscovery()
                socket.connect()
                socket.outputStream.write(bytes)
                socket.outputStream.write('\n'.code)
                socket.outputStream.flush()
                val buf = ByteArray(MAX_CMD_BYTES)
                val n = socket.inputStream.read(buf)
                val reply = if (n > 0) String(buf, 0, n, Charsets.UTF_8).trim() else ""
                call.resolve(JSObject().put("ok", true).put("reply", reply))
            }
        } catch (e: Exception) {
            call.reject("Bluetooth RFCOMM failed: ${e.message}")
        }
    }
}
