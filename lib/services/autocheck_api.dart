import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

class AutoCheckApi {
  // Override for a physical phone or hosted backend with
  // --dart-define=API_BASE_URL=https://your-api.example
  static const String _configuredBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: '',
  );

  // Windows/macOS/Linux/web use localhost. Android Emulator reaches the host
  // computer through 10.0.2.2. A physical phone needs the PC's LAN IP override.
  static String get baseUrl {
    if (_configuredBaseUrl.isNotEmpty) return _configuredBaseUrl;
    if (kIsWeb) return 'http://127.0.0.1:8000';
    if (defaultTargetPlatform == TargetPlatform.android) {
      return 'http://10.0.2.2:8000';
    }
    return 'http://127.0.0.1:8000';
  }

  static Future<Map<String, dynamic>> checkCar({
    String? vin,
    String? plate,
  }) async {
    final uri = Uri.parse('$baseUrl/check-car');

    try {
      final response = await http
          .post(
            uri,
            headers: const {'Content-Type': 'application/json'},
            body: jsonEncode({
              'vin': vin,
              'plate': plate,
            }),
          )
          .timeout(const Duration(seconds: 20));

      final dynamic decoded = jsonDecode(response.body);

      if (response.statusCode == 200) {
        if (decoded is Map<String, dynamic>) {
          return decoded;
        }
        throw const FormatException('Сервер вернул данные в неизвестном формате');
      }

      if (decoded is Map<String, dynamic>) {
        final detail = decoded['detail'];
        throw Exception(
          detail?.toString() ?? 'Ошибка сервера: ${response.statusCode}',
        );
      }

      throw Exception('Ошибка сервера: ${response.statusCode}');
    } on TimeoutException {
      throw Exception('Сервер не ответил за 20 секунд');
    } on FormatException {
      throw Exception('Сервер вернул некорректный ответ');
    } on http.ClientException {
      throw Exception('Не удалось подключиться к серверу. Проверьте адрес и доступность сервера');
    }
  }
}
