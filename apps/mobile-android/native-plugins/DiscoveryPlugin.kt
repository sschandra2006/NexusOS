package org.nexusos.mobile

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin

/**
 * Android NsdManager Auto-Discovery for NexusOS Desktop (`_nexus._tcp.`).
 * Finds your laptop automatically on Wi-Fi without typing LAN IP addresses.
 */
@CapacitorPlugin(name = "NexusDiscovery")
class DiscoveryPlugin : Plugin() {
    companion object {
        const val SERVICE_TYPE = "_nexus._tcp."
    }

    private var nsdManager: NsdManager? = null
    private var listener: NsdManager.DiscoveryListener? = null

    @PluginMethod
    fun start(call: PluginCall) {
        stopInternal()
        nsdManager = context.getSystemService(Context.NSD_SERVICE) as? NsdManager
        val mgr = nsdManager ?: run {
            call.reject("NsdManager unavailable on this device.")
            return
        }

        listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(regType: String) {}
            override fun onServiceFound(service: NsdServiceInfo) {
                if (!service.serviceType.contains("_nexus._tcp")) return
                mgr.resolveService(service, object : NsdManager.ResolveListener {
                    override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {}
                    override fun onServiceResolved(info: NsdServiceInfo) {
                        val host = info.host?.hostAddress ?: return
                        val fp = info.attributes["fp"]?.let { String(it, Charsets.UTF_8) } ?: ""
                        val relay = info.attributes["relay"]?.let { String(it, Charsets.UTF_8) == "1" } ?: false
                        val ev = JSObject()
                            .put("name", info.serviceName)
                            .put("host", host)
                            .put("port", info.port)
                            .put("url", "http://$host:${info.port}")
                            .put("fingerprint", fp)
                            .put("hasRelay", relay)
                        notifyListeners("desktopFound", ev)
                    }
                })
            }
            override fun onServiceLost(service: NsdServiceInfo) {}
            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) { stopInternal() }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) { stopInternal() }
        }

        mgr.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
        call.resolve(JSObject().put("ok", true).put("serviceType", SERVICE_TYPE))
    }

    @PluginMethod
    fun stop(call: PluginCall) {
        stopInternal()
        call.resolve(JSObject().put("ok", true))
    }

    private fun stopInternal() {
        val l = listener ?: return
        listener = null
        try {
            nsdManager?.stopServiceDiscovery(l)
        } catch (_: Exception) {}
    }
}
