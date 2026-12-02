import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'services/autocheck_api.dart';


void main() {
  runApp(const AutoCheckApp());
}

class AutoCheckApp extends StatelessWidget {
  const AutoCheckApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'AutoCheck',
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF101522),
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.blue,
          brightness: Brightness.dark,
        ),
      ),
      home: const HomeScreen(),
    );
  }
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final TextEditingController _plateController =
      TextEditingController();

  final TextEditingController _vinController =
      TextEditingController();
  bool _isChecking = false;

  @override
  void dispose() {
    _plateController.dispose();
    _vinController.dispose();
    super.dispose();
  }
  Future<void> _checkCar() async {
    if (_isChecking) return;

    final plate = _plateController.text.trim().toUpperCase();
    final vin = _vinController.text.trim().toUpperCase();

    if (plate.isEmpty && vin.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Введите госномер или VIN автомобиля'),
        ),
      );
      return;
    }

    if (vin.isNotEmpty) {
      if (vin.length != 17) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('VIN должен содержать 17 символов'),
          ),
        );
        return;
      }

      if (RegExp(r'[^A-HJ-NPR-Z0-9]').hasMatch(vin)) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('VIN содержит недопустимые символы'),
          ),
        );
        return;
      }
    }

    setState(() => _isChecking = true);

    try {
      final result = await AutoCheckApi.checkCar(
        vin: vin.isEmpty ? null : vin,
        plate: plate.isEmpty ? null : plate,
      );

      if (!mounted) return;

      await Navigator.push(
        context,
        MaterialPageRoute(
          builder: (context) => ReportScreen(
            plate: plate,
            vin: vin,
            result: result,
          ),
        ),
      );
    } catch (e) {
      if (!mounted) return;

      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Не удалось выполнить проверку: $e'),
        ),
      );
    } finally {
      if (mounted) {
        setState(() => _isChecking = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text(
          'AutoCheck',
          style: TextStyle(fontWeight: FontWeight.bold),
        ),
        centerTitle: true,
      ),
      body: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SizedBox(height: 35),
            const Icon(
              Icons.directions_car,
              size: 85,
              color: Colors.blue,
            ),
            const SizedBox(height: 20),
            const Text(
              'Проверка автомобиля',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 25,
                fontWeight: FontWeight.bold,
              ),
            ),
            const SizedBox(height: 12),
            const Text(
              'Узнай всю историю автомобиля перед покупкой',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 35),
            TextField(
              controller: _plateController,
              maxLength: 9,
textCapitalization: TextCapitalization.characters,
inputFormatters: [
  TextInputFormatter.withFunction((oldValue, newValue) {
    final text = newValue.text
        .toUpperCase()
        .replaceAll(RegExp(r'[^АВЕКМНОРСТУХ0-9]'), '');

    return TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(
        offset: text.length,
      ),
    );
  }),
],
              decoration: const InputDecoration(
                labelText: 'Государственный номер',
                hintText: 'А123АА777',
                prefixIcon: Icon(Icons.directions_car),
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 18),
            TextField(
              controller: _vinController,
              maxLength: 17,
              textCapitalization: TextCapitalization.characters,
              inputFormatters: [
  TextInputFormatter.withFunction((oldValue, newValue) {
    final text = newValue.text
        .toUpperCase()
        .replaceAll(RegExp(r'[^A-HJ-NPR-Z0-9]'), '');

    return TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(
        offset: text.length,
      ),
    );
  }),
],
              decoration: const InputDecoration(
                labelText: 'VIN автомобиля',
                hintText: 'Введите VIN',
                prefixIcon: Icon(Icons.numbers),
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 25),
            SizedBox(
              height: 55,
              child: ElevatedButton(
                onPressed: _isChecking ? null : _checkCar,
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.blue,
                  foregroundColor: Colors.white,
                ),
                child: _isChecking
                    ? const SizedBox(
                        width: 22,
                        height: 22,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: Colors.white,
                        ),
                      )
                    : const Text(
                        'Проверить автомобиль',
                        style: TextStyle(fontSize: 17),
                      ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class ReportScreen extends StatelessWidget {
  final String plate;
  final String vin;
  final Map<String, dynamic> result;

  const ReportScreen({
    super.key,
    required this.plate,
    required this.vin,
    required this.result,
  });

  Widget reportItem(String title, String status) {
  return Card(
    margin: const EdgeInsets.only(bottom: 10),
    color: const Color(0xFF1B263B),
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(14),
    ),
    child: ListTile(
      contentPadding: const EdgeInsets.symmetric(
        horizontal: 16,
        vertical: 8,
      ),
      leading: Container(
        width: 42,
        height: 42,
        decoration: BoxDecoration(
          color: Colors.blue.withValues(alpha: 0.15),
          shape: BoxShape.circle,
        ),
        child: const Icon(
          Icons.info_outline,
          color: Colors.blue,
        ),
      ),
      title: Text(
        title,
        style: const TextStyle(
          fontWeight: FontWeight.bold,
        ),
      ),
      subtitle: Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Row(
          children: [
            const Icon(
              Icons.hourglass_empty,
              size: 15,
              color: Colors.orangeAccent,
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                status,
                style: const TextStyle(
                  color: Colors.orangeAccent,
                  fontSize: 12,
                ),
              ),
            ),
          ],
        ),
      ),
      trailing: const Icon(
        Icons.chevron_right,
        color: Colors.white54,
      ),
    ),
  );
}

  @override
  Widget build(BuildContext context) {
    final report = result['report'] is Map
        ? result['report'] as Map<String, dynamic>
        : <String, dynamic>{};
    final vehicle = report['vehicle'] is Map
        ? report['vehicle'] as Map<String, dynamic>
        : <String, dynamic>{};
    final make = vehicle['make']?.toString();
    final model = vehicle['model']?.toString();
    final year = vehicle['year']?.toString();
    final category = vehicle['category']?.toString();

    return Scaffold(
      appBar: AppBar(
        title: const Text('Отчёт AutoCheck'),
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Icon(
            Icons.directions_car,
            size: 65,
            color: Colors.blue,
          ),
          const Text(
            'Краткий отчёт',
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 25,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 20),

          Card(
            child: ListTile(
              title: const Text('Госномер'),
              subtitle: Text(
                plate.isEmpty ? 'Не указан' : plate,
              ),
            ),
          ),

          Card(
            child: ListTile(
              title: const Text('VIN'),
              subtitle: Text(
                vin.isEmpty ? 'Не указан' : vin,
              ),
            ),
          ),
          Card(
  elevation: 3,
  child: Padding(
    padding: const EdgeInsets.all(16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Характеристики автомобиля',
          style: TextStyle(
            fontSize: 19,
            fontWeight: FontWeight.bold,
          ),
        ),
        const Divider(height: 25),
        if (category != null && category.isNotEmpty)
          ListTile(
            leading: const Icon(Icons.category),
            title: const Text('Тип кузова / категория'),
            subtitle: Text(category),
          ),
        ListTile(
          leading: const Icon(Icons.directions_car),
          title: const Text('Марка'),
          subtitle: Text(make == null || make.isEmpty ? 'Пока не определена' : make),
        ),
        ListTile(
          leading: const Icon(Icons.car_rental),
          title: const Text('Модель'),
          subtitle: Text(model == null || model.isEmpty ? 'Пока не определена' : model),
        ),
        ListTile(
          leading: const Icon(Icons.calendar_today),
          title: const Text('Год выпуска'),
          subtitle: Text(year == null || year.isEmpty ? 'Пока не определён' : year),
        ),
      ],
    ),
  ),
),

          Card(
            color: Colors.blue.withValues(alpha: 0.12),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Ответ сервера: ${result['status'] ?? 'получен'}',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                  ),
                  if (result['message'] != null) ...[
                    const SizedBox(height: 6),
                    Text(result['message'].toString()),
                  ],
                ],
              ),
            ),
          ),

          const SizedBox(height: 20),

          const Text(
            'Результаты проверки',
            style: TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.bold,
            ),
          ),

          reportItem(
            'История ДТП',
            'Ожидает подключения источника',
          ),
          reportItem(
            'Ограничения ГИБДД',
            'Ожидает подключения источника',
          ),
          reportItem(
            'Залог автомобиля',
            'Ожидает подключения источника',
          ),
          reportItem(
            'История пробега',
            'Ожидает подключения источника',
          ),

          const SizedBox(height: 20),

          Card(
            color: Colors.blue.withValues(alpha: 0.15),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                children: [
                  const Icon(
                    Icons.lock,
                    size: 40,
                    color: Colors.blue,
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'Полный отчёт AutoCheck',
                    style: TextStyle(
                      fontSize: 20,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'Подробная история автомобиля, '
                    'регистрации, ДТП и другие сведения.',
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 15),
                  const Text(
                    '299 ₽',
                    style: TextStyle(
                      fontSize: 28,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'Скоро доступно',
                    style: TextStyle(color: Colors.blue),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}