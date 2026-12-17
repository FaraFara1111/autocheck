import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'autocheck_api.dart';

class AuthApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _tokenKey = 'autocheck_access_token';
  static const String _accountIdKey = 'autocheck_account_id';
  // Store token and account identity as one secure value so an interrupted
  // login cannot pair a new token with the previous account's purchase keys.
  static const String _sessionKey = 'autocheck_session';
  static final Map<String, Future<String>> _pendingKeyLoads = {};
  static final Map<String, Future<Map<String, dynamic>>> _fullReportRequests = {};

  static Future<Map<String, dynamic>?> _readStoredSession() async {
    final raw = await _storage.read(key: _sessionKey);
    if (raw == null || raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) return decoded;
      if (decoded is Map) return Map<String, dynamic>.from(decoded);
    } on FormatException {
      // Fall back to the legacy keys if a previous write was interrupted.
    }
    return null;
  }

  static Future<String?> readToken() async {
    final session = await _readStoredSession();
    if (session != null) return session['access_token']?.toString();
    return _storage.read(key: _tokenKey);
  }

  static Future<String?> _readAccountId() async {
    final session = await _readStoredSession();
    if (session != null) {
      final value = session['account_id']?.toString();
      return value == null || value.isEmpty ? null : value;
    }
    return _storage.read(key: _accountIdKey);
  }

  static Future<void> saveToken(String token) async {
    final session = await _readStoredSession();
    if (session != null) {
      session['access_token'] = token;
      await _storage.write(key: _sessionKey, value: jsonEncode(session));
    } else {
      await _storage.write(key: _tokenKey, value: token);
    }
  }

  static Future<void> clearToken() async {
    // Remove legacy fallback keys before the canonical session so an
    // interrupted clear cannot resurrect a stale legacy account.
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _accountIdKey);
    await _storage.delete(key: _sessionKey);
  }

  static Future<void> _clearSessionIfTokenMatches(String token) async {
    final session = await _readStoredSession();
    if (session != null) {
      if (session['access_token']?.toString() == token) {
        await clearToken();
      }
      return;
    }
    final currentToken = await _storage.read(key: _tokenKey);
    if (currentToken == token) await clearToken();
  }

  static Future<void> _writeAccountIdForToken(
      String token, String accountId) async {
    final session = await _readStoredSession();
    if (session != null) {
      // Do not attach an old request's account ID to a newly logged-in user.
      if (session['access_token']?.toString() != token) return;
      session['account_id'] = accountId;
      await _storage.write(key: _sessionKey, value: jsonEncode(session));
    } else {
      final currentToken = await _storage.read(key: _tokenKey);
      if (currentToken == token) {
        await _storage.write(key: _accountIdKey, value: accountId);
      }
    }
  }

  static Future<Map<String, dynamic>> register({
    required String email,
    required String password,
  }) async {
    final data = await _send(
      'POST',
      '/auth/register',
      body: {'email': email, 'password': password},
    );
    await _saveSession(data);
    return data;
  }

  static Future<Map<String, dynamic>> login({
    required String email,
    required String password,
  }) async {
    final data = await _send(
      'POST',
      '/auth/login',
      body: {'email': email, 'password': password},
    );
    await _saveSession(data);
    return data;
  }

  static Future<Map<String, dynamic>> fullReport({
    String? vin,
    String? plate,
  }) async {
    // Read token and account ID from the same committed session snapshot.
    final session = await _readStoredSession();
    final token = session != null
        ? session['access_token']?.toString()
        : await _storage.read(key: _tokenKey);
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    var accountId = session != null
        ? session['account_id']?.toString()
        : await _storage.read(key: _accountIdKey);
    if (accountId == null || accountId.isEmpty) {
      final profile = await _send('GET', '/auth/me', token: token);
      accountId = profile['account_id']?.toString();
      if (accountId == null || accountId.isEmpty) {
        throw const AuthException('Не удалось определить аккаунт для безопасного повтора покупки');
      }
      await _writeAccountIdForToken(token, accountId);
    }
    final keyStorageName = _fullReportKeyStorageName(accountId, vin, plate);
    final existingRequest = _fullReportRequests[keyStorageName];
    if (existingRequest != null) {
      final result = await existingRequest;
      return {...result, '_autocheck_account_id': accountId};
    }

    final request = _performFullReport(
      token: token,
      storageKey: keyStorageName,
      vin: vin,
      plate: plate,
    );
    _fullReportRequests[keyStorageName] = request;
    try {
      final result = await request;
      // Carry the owner identity with the result so a logout/account switch
      // while the request is in flight cannot acknowledge another account's key.
      return {...result, '_autocheck_account_id': accountId};
    } finally {
      if (identical(_fullReportRequests[keyStorageName], request)) {
        _fullReportRequests.remove(keyStorageName);
      }
    }
  }

  static Future<Map<String, dynamic>> _performFullReport({
    required String token,
    required String storageKey,
    String? vin,
    String? plate,
  }) async {
    final idempotencyKey = await _pendingFullReportKey(storageKey);
    try {
      // Keep the key after success until the UI confirms that it displayed
      // the purchased report. A lost screen must be able to replay the same
      // server-side purchase instead of creating a second charge.
      return await _send(
        'POST',
        '/check-car/full',
        token: token,
        body: {'vin': vin, 'plate': plate},
        extraHeaders: {'Idempotency-Key': idempotencyKey},
      );
    } on AuthException catch (error) {
      // A gateway 502 or an unconfirmed response may arrive after the backend
      // committed the charge. Preserve the key for all ambiguous outcomes.
      if (const {400, 402, 422}.contains(error.statusCode)) {
        await _storage.delete(key: storageKey);
      }
      rethrow;
    }
  }

  static String _fullReportKeyStorageName(
      String accountId, String? vin, String? plate) {
    final vehicle = '${vin?.trim().toUpperCase() ?? ''}|'
        '${plate?.replaceAll(' ', '').replaceAll('-', '').toUpperCase() ?? ''}';
    final encodedAccount = base64Url.encode(utf8.encode(accountId));
    return 'autocheck_full_report_${encodedAccount}_${base64Url.encode(utf8.encode(vehicle))}';
  }

  static Future<String> _pendingFullReportKey(String storageKey) {
    final existingLoad = _pendingKeyLoads[storageKey];
    if (existingLoad != null) return existingLoad;
    final load = _createOrReadPendingFullReportKey(storageKey);
    _pendingKeyLoads[storageKey] = load;
    return load.whenComplete(() {
      _pendingKeyLoads.remove(storageKey);
    });
  }

  static Future<String> _createOrReadPendingFullReportKey(String storageKey) async {
    final existing = await _storage.read(key: storageKey);
    if (existing != null && existing.isNotEmpty) return existing;

    final random = Random.secure();
    final bytes = List<int>.generate(16, (_) => random.nextInt(256));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    final hex = bytes.map((byte) => byte.toRadixString(16).padLeft(2, '0')).join();
    final key = '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
        '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
    await _storage.write(key: storageKey, value: key);
    return key;
  }

  static Future<void> acknowledgeFullReport({
    String? accountId,
    String? vin,
    String? plate,
  }) async {
    final resolvedAccountId = accountId ?? await _readAccountId();
    if (resolvedAccountId == null || resolvedAccountId.isEmpty) return;
    await _storage.delete(
      key: _fullReportKeyStorageName(resolvedAccountId, vin, plate),
    );
  }

  static Future<Map<String, dynamic>> me() async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw AuthException('Войдите в аккаунт');
    }

    try {
      return await _send(
        'GET',
        '/auth/me',
        token: token,
      );
    } on AuthException catch (error) {
      if (error.statusCode == 401) {
        await _clearSessionIfTokenMatches(token);
      }
      rethrow;
    }
  }


  static Future<Map<String, dynamic>> redeemPromo(String code) async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    return _send('POST', '/promo/redeem',
        token: token, body: {'code': code});
  }

  static Future<List<Map<String, dynamic>>> walletHistory() async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    final data = await _send('GET', '/wallet/history', token: token);
    final items = data['items'];
    if (items is! List) return [];
    return items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> adminOverview() async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('GET', '/admin/overview', token: token);
  }

  static Future<List<Map<String, dynamic>>> adminUsers() async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    final data = await _send('GET', '/admin/users', token: token);
    final items = data['items'];
    if (items is! List) return [];
    return items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> adminAdjustWallet({
    required String email,
    required int delta,
    required String bucket,
    required String reason,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('POST', '/admin/wallet/adjust', token: token, body: {
      'email': email, 'delta': delta, 'bucket': bucket, 'reason': reason,
    });
  }

  static Future<Map<String, dynamic>> adminCreatePromo({
    required String code,
    required int giftChecks,
    int? maxActivations,
    String? expiresAt,
    String? label,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('POST', '/admin/promocodes', token: token, body: {
      'code': code,
      'gift_checks': giftChecks,
      'max_activations': maxActivations,
      'expires_at': expiresAt,
      'label': label,
    });
  }

  static Future<void> logout() async {
    final token = await readToken();
    if (token == null) return;

    try {
      await _send('POST', '/auth/logout', token: token);
    } finally {
      await clearToken();
      await _storage.delete(key: _accountIdKey);
      // Pending report keys intentionally remain isolated under their account ID.
    }
  }

  static Future<void> _saveSession(Map<String, dynamic> data) async {
    final token = data['access_token']?.toString();
    if (token == null || token.isEmpty) {
      throw AuthException('Сервер не выдал токен авторизации');
    }
    final accountId = data['account_id']?.toString();
    // One secure write is the session commit point: readers always observe
    // either the previous complete session or this complete new session.
    await _storage.write(
      key: _sessionKey,
      value: jsonEncode({
        'access_token': token,
        'account_id': accountId != null && accountId.isNotEmpty ? accountId : null,
      }),
    );
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _accountIdKey);
  }

  static Future<Map<String, dynamic>> _send(
    String method,
    String path, {
    Map<String, dynamic>? body,
    String? token,
    Map<String, String>? extraHeaders,
  }) async {
    final uri = Uri.parse('${AutoCheckApi.baseUrl}$path');
    try {
      late http.Response response;
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
        ...?extraHeaders,
      };

      if (method == 'GET') {
        response = await http.get(uri, headers: headers)
            .timeout(const Duration(seconds: 20));
      } else {
        response = await http.post(
          uri,
          headers: headers,
          body: jsonEncode(body ?? <String, dynamic>{}),
        ).timeout(Duration(seconds: path == '/check-car/full' ? 360 : 20));
      }

      dynamic decoded;
      try {
        decoded = jsonDecode(response.body);
      } on FormatException {
        throw AuthException('Сервер вернул некорректный ответ',
            statusCode: response.statusCode);
      }

      if (response.statusCode >= 200 && response.statusCode < 300) {
        if (decoded is Map<String, dynamic>) return decoded;
        throw AuthException('Неизвестный формат ответа сервера');
      }

      final detail = decoded is Map ? decoded['detail'] : null;
      throw AuthException(
        detail?.toString() ?? 'Ошибка сервера: ${response.statusCode}',
        statusCode: response.statusCode,
      );
    } on TimeoutException {
      throw AuthException(path == '/check-car/full'
          ? 'Поставщик не ответил за 6 минут'
          : 'Сервер не ответил за 20 секунд');
    } on http.ClientException {
      throw AuthException(
        'Не удалось подключиться к серверу. Проверьте адрес и доступность сервера',
      );
    }
  }
}

class AuthException implements Exception {
  final String message;
  final int? statusCode;

  const AuthException(this.message, {this.statusCode});

  @override
  String toString() => message;
}
