import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

class AutoCheckApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _shortReportKeysStorageKey =
      'autocheck_pending_short_report_keys';
  static final Random _random = Random.secure();
  static Future<void> _storageQueue = Future<void>.value();
  // Android Emulator reaches the computer through 10.0.2.2.
  // For a physical phone, pass the computer's LAN address with
  // --dart-define=API_BASE_URL=http://192.168.x.x:8000
  static const String baseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'https://autocheck-44d862.apps.dada-tuda.ru',
  );

  static Future<Map<String, dynamic>> checkCar({
    String? vin,
    String? plate,
  }) async {
    final uri = Uri.parse('$baseUrl/check-car');
    final normalizedVin = (vin ?? '').trim().toUpperCase();
    final normalizedPlate = (plate ?? '')
        .replaceAll(RegExp(r'\s+'), '')
        .replaceAll('-', '')
        .toUpperCase();
    final vehicleKey = _shortReportVehicleKey(normalizedVin, normalizedPlate);
    final idempotencyKey = await _pendingShortReportKey(vehicleKey);

    try {
      final response = await http
          .post(
            uri,
            headers: {
              'Content-Type': 'application/json',
              'Idempotency-Key': idempotencyKey,
            },
            body: jsonEncode({
              'vin': normalizedVin.isEmpty ? null : normalizedVin,
              'plate': normalizedPlate.isEmpty ? null : normalizedPlate,
            }),
          )
          .timeout(const Duration(seconds: 60));

      final dynamic decoded = jsonDecode(response.body);

      if (response.statusCode == 200) {
        if (decoded is Map<String, dynamic>) {
          // Keep the key until the caller has durably saved the report locally.
          // A retry after a crash can then replay the server's cached response.
          return decoded;
        }
        throw const FormatException('Сервер вернул данные в неизвестном формате');
      }

      if (decoded is Map<String, dynamic>) {
        final detail = decoded['detail'];
        if (response.statusCode < 500 &&
            response.statusCode != 409 &&
            response.statusCode != 424 &&
            response.statusCode != 429) {
          await _clearPendingShortReportKey(vehicleKey, idempotencyKey);
        }
        throw Exception(
          detail?.toString() ?? 'Ошибка сервера: ${response.statusCode}',
        );
      }

      throw Exception('Ошибка сервера: ${response.statusCode}');
    } on TimeoutException {
      throw Exception('Сервер не ответил за 60 секунд. Проверьте доступность источника данных.');
    } on FormatException {
      throw Exception('Сервер вернул некорректный ответ');
    } on http.ClientException {
      throw Exception('Не удалось подключиться к серверу. Проверьте адрес и доступность сервера');
    }
  }

  static String _shortReportVehicleKey(String vin, String plate) => '$vin|$plate';

  static Future<void> acknowledgeShortReport({
    String? vin,
    String? plate,
  }) async {
    final normalizedVin = (vin ?? '').trim().toUpperCase();
    final normalizedPlate = (plate ?? '')
        .replaceAll(RegExp(r'\s+'), '')
        .replaceAll('-', '')
        .toUpperCase();
    final vehicleKey = _shortReportVehicleKey(normalizedVin, normalizedPlate);
    await _serializeStorage(() async {
      final keys = await _readPendingShortReportKeys();
      if (!keys.containsKey(vehicleKey)) return;
      keys.remove(vehicleKey);
      if (keys.isEmpty) {
        await _storage.delete(key: _shortReportKeysStorageKey);
      } else {
        await _writePendingShortReportKeys(keys);
      }
    });
  }

  static Future<String> _pendingShortReportKey(String vehicleKey) {
    return _serializeStorage(() async {
      final keys = await _readPendingShortReportKeys();
      final existing = keys[vehicleKey];
      if (existing != null && existing.isNotEmpty) return existing;

      final bytes = List<int>.generate(16, (_) => _random.nextInt(256));
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      final hex = bytes.map((byte) => byte.toRadixString(16).padLeft(2, '0')).join();
      final key = '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
          '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
      keys[vehicleKey] = key;
      await _writePendingShortReportKeys(keys);
      return key;
    });
  }

  static Future<void> _clearPendingShortReportKey(
    String vehicleKey,
    String idempotencyKey,
  ) {
    return _serializeStorage(() async {
      final keys = await _readPendingShortReportKeys();
      if (keys[vehicleKey] != idempotencyKey) return;
      keys.remove(vehicleKey);
      if (keys.isEmpty) {
        await _storage.delete(key: _shortReportKeysStorageKey);
      } else {
        await _writePendingShortReportKeys(keys);
      }
    });
  }

  static Future<Map<String, String>> _readPendingShortReportKeys() async {
    final encoded = await _storage.read(key: _shortReportKeysStorageKey);
    if (encoded == null) return {};
    final decoded = jsonDecode(encoded);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('Stored short-report keys are invalid');
    }
    final keys = <String, String>{};
    for (final entry in decoded.entries) {
      if (entry.value is! String) {
        throw const FormatException('Stored short-report keys are invalid');
      }
      keys[entry.key] = entry.value as String;
    }
    return keys;
  }

  static Future<void> _writePendingShortReportKeys(
    Map<String, String> keys,
  ) async {
    await _storage.write(
      key: _shortReportKeysStorageKey,
      value: jsonEncode(keys),
    );
  }

  static Future<T> _serializeStorage<T>(Future<T> Function() operation) {
    final result = Completer<T>();
    _storageQueue = _storageQueue.then((_) async {
      try {
        result.complete(await operation());
      } catch (error, stackTrace) {
        result.completeError(error, stackTrace);
      }
    });
    return result.future;
  }
}
