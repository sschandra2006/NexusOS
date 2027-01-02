package org.nexusos.mobile

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin

/**
 * Helper for OEM Android battery limits (Samsung, Xiaomi, OnePlus, Vivo, Oppo, etc.).
 * Lets any user jump straight to Unrestricted Battery settings in 1 tap.
 */
@CapacitorPlugin(name = "BatteryGuide")
class BatteryGuidePlugin : Plugin() {
    @PluginMethod
    fun status(call: PluginCall) {
        val pm = context.getSystemService(PowerManager::class.java)
        val ignoring = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && pm != null) {
            pm.isIgnoringBatteryOptimizations(context.packageName)
        } else true
        val powerSave = pm?.isPowerSaveMode ?: false
        call.resolve(
            JSObject()
                .put("ignoringOptimizations", ignoring)
                .put("powerSaveMode", powerSave)
                .put("manufacturer", Build.MANUFACTURER)
                .put("model", Build.MODEL)
        )
    }

    @PluginMethod
    fun openSettings(call: PluginCall) {
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
            data = Uri.fromParts("package", context.packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        call.resolve(JSObject().put("ok", true))
    }
}
