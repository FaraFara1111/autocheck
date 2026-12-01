import 'dart:convert';
import 'package:http/http.dart' as http;

class AutoCheckApi {
  static const String baseUrl = 'http://127.0.0.1:8000';

  static Future<Map<String, dynamic>> checkCar({
    String? vin,
    String? plate,
  }) async {
    final response = await http.post(
      Uri.parse('$baseUrl/check-car'),
      headers: {
        'Content-Type': 'application/json',
      },
      body: jsonEncode({
        'vin': vin,
        'plate': plate,
      }),
    );

    if (response.statusCode == 200) {
      return jsonDecode(response.body) as Map<String, dynamic>;
    }

    throw Exception(
      'Ошибка сервера: ${response.statusCode}',
    );
  }
}