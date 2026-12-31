import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class ShortCheckLimitException implements Exception {
  final String message;
  const ShortCheckLimitException(this.message);
  @override
  String toString() => message;
}

class AutoCheckApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _tokenKey = 'autocheck_access_token';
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

    try {
      final token = await _storage.read(key: _tokenKey);
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token != null && token.isNotEmpty) 'Authorization': 'Bearer $token',
      };
      final response = await http
          .post(
            uri,
            headers: headers,
            body: jsonEncode({
              'vin': vin,
              'plate': plate,
            }),
          )
          .timeout(const Duration(seconds: 60));

      final dynamic decoded = jsonDecode(response.body);

      if (response.statusCode == 200) {
        if (decoded is Map<String, dynamic>) {
          return decoded;
        }
        throw const FormatException('Сервер вернул данные в неизвестном формате');
      }

      if (decoded is Map<String, dynamic>) {
        final detail = decoded['detail']?.toString() ?? '';
        final normalizedDetail = detail.toLowerCase();
        if (response.statusCode == 429 &&
            normalizedDetail.contains('лимит') &&
            normalizedDetail.contains('кратк')) {
          throw ShortCheckLimitException(
            detail.isEmpty ? 'Бесплатный лимит кратких проверок на сегодня исчерпан.' : detail,
          );
        }
        throw Exception(
          detail.isNotEmpty ? detail : 'Ошибка сервера: ${response.statusCode}',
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
}
