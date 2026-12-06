import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

class AutoCheckApi {
  // Override with --dart-define=API_BASE_URL=... when needed.
  // Android Emulator uses 10.0.2.2 to reach the host computer.
  // Windows, macOS, Linux and web running on this computer use localhost.
  // A physical phone needs the computer's LAN address via API_BASE_URL.
  static String get baseUrl {
    const configuredUrl = String.fromEnvironment('API_BASE_URL');
    if (configuredUrl.isNotEmpty) return configuredUrl;

    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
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
