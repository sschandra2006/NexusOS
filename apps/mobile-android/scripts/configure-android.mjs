import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const androidDir = path.join(root, 'android');

if (!fs.existsSync(androidDir)) {
  console.error('android/ not found. Run `npx cap add android` first.');
  process.exit(1);
}

const KOTLIN_VERSION = '2.0.21';
const PLUGINS = [
  'ModelSetupPlugin',
  'FtsCorpusPlugin',
  'DiscoveryPlugin',
  'LlamaEnginePlugin',
  'BluetoothBridgePlugin',
  'BatteryGuidePlugin',
  'ChatHistoryPlugin',
  'WebCrawlerPlugin',
];

// 1. Copy network_security_config.xml
const xmlDir = path.join(androidDir, 'app', 'src', 'main', 'res', 'xml');
fs.mkdirSync(xmlDir, { recursive: true });
fs.copyFileSync(
  path.join(__dirname, 'network_security_config.xml'),
  path.join(xmlDir, 'network_security_config.xml')
);

// 2. Patch root android/build.gradle with Kotlin Gradle plugin classpath
const rootGradlePath = path.join(androidDir, 'build.gradle');
let rootGradle = fs.readFileSync(rootGradlePath, 'utf8');
if (!rootGradle.includes('kotlin-gradle-plugin')) {
  rootGradle = rootGradle.replace(
    /dependencies\s*\{/,
    `dependencies {\n        classpath "org.jetbrains.kotlin:kotlin-gradle-plugin:${KOTLIN_VERSION}"`
  );
  fs.writeFileSync(rootGradlePath, rootGradle, 'utf8');
}

// 3. Patch android/app/build.gradle: Kotlin + optional CMake NDK (arm64-v8a)
const appGradlePath = path.join(androidDir, 'app', 'build.gradle');
let appGradle = fs.readFileSync(appGradlePath, 'utf8');
const hasLlamaSrc = fs.existsSync(path.join(root, 'third_party', 'llama.cpp', 'CMakeLists.txt'));

if (!appGradle.includes("kotlin-android")) {
  appGradle = appGradle.replace(
    /apply plugin:\s*'com\.android\.application'/,
    `apply plugin: 'com.android.application'\napply plugin: 'kotlin-android'`
  );
}
if (!appGradle.includes('kotlin-stdlib')) {
  appGradle = appGradle.replace(
    /dependencies\s*\{/,
    `dependencies {\n    implementation "org.jetbrains.kotlin:kotlin-stdlib:${KOTLIN_VERSION}"`
  );
}
if (!appGradle.includes('kotlinOptions')) {
  const javaMatch = appGradle.match(/sourceCompatibility\s+JavaVersion\.VERSION_(\d+)/);
  const jvmTarget = javaMatch ? javaMatch[1] : '17';
  appGradle = appGradle.replace(
    /android\s*\{/,
    `android {\n    kotlinOptions {\n        jvmTarget = '${jvmTarget}'\n    }`
  );
}
if (hasLlamaSrc && !appGradle.includes('nexus_llama_jni') && !appGradle.includes('../../../cpp/CMakeLists.txt')) {
  appGradle = appGradle.replace(
    /defaultConfig\s*\{/,
    `defaultConfig {\n        ndk {\n            abiFilters "arm64-v8a"\n        }\n        externalNativeBuild {\n            cmake {\n                arguments "-DANDROID_STL=c++_shared", "-DCMAKE_BUILD_TYPE=Release"\n            }\n        }`
  );
  appGradle = appGradle.replace(
    /buildTypes\s*\{/,
    `externalNativeBuild {\n        cmake {\n            path file("../../../cpp/CMakeLists.txt")\n            version "3.22.1"\n        }\n    }\n    buildTypes {`
  );
}
fs.writeFileSync(appGradlePath, appGradle, 'utf8');

// 4. Patch AndroidManifest.xml with permissions & networkSecurityConfig
const manifestPath = path.join(androidDir, 'app', 'src', 'main', 'AndroidManifest.xml');
let manifest = fs.readFileSync(manifestPath, 'utf8');
const perms = [
  'android.permission.INTERNET',
  'android.permission.ACCESS_NETWORK_STATE',
  'android.permission.CHANGE_WIFI_MULTICAST_STATE',
  'android.permission.BLUETOOTH',
  'android.permission.BLUETOOTH_CONNECT',
  'android.permission.WAKE_LOCK',
];
for (const p of perms) {
  if (!manifest.includes(p)) {
    const extra = p === 'android.permission.BLUETOOTH' ? ' android:maxSdkVersion="30"' : '';
    manifest = manifest.replace(
      '</manifest>',
      `    <uses-permission android:name="${p}"${extra} />\n</manifest>`
    );
  }
}
if (!manifest.includes('networkSecurityConfig')) {
  manifest = manifest.replace(
    '<application',
    '<application\n        android:networkSecurityConfig="@xml/network_security_config"'
  );
}
fs.writeFileSync(manifestPath, manifest, 'utf8');

// 5. Generate MainActivity.kt registering all 8 native plugins (remove duplicate MainActivity.java)
const javaDir = path.join(androidDir, 'app', 'src', 'main', 'java', 'org', 'nexusos', 'mobile');
fs.mkdirSync(javaDir, { recursive: true });
const oldJava = path.join(javaDir, 'MainActivity.java');
if (fs.existsSync(oldJava)) fs.rmSync(oldJava);

const regLines = PLUGINS.map((p) => `        registerPlugin(${p}::class.java)`).join('\n');
const mainActivityKt = `package org.nexusos.mobile

import android.os.Bundle
import com.getcapacitor.BridgeActivity

class MainActivity : BridgeActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
${regLines}
        super.onCreate(savedInstanceState)
    }
}
`;
fs.writeFileSync(path.join(javaDir, 'MainActivity.kt'), mainActivityKt, 'utf8');

console.log(`Configured Android project: Kotlin ${KOTLIN_VERSION}, ${PLUGINS.length} plugins registered, cmake=${hasLlamaSrc}`);
