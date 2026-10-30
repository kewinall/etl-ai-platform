import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Properties;

/** Fixed, read-only P4 trial check. Password arrives only on stdin. */
class P4VerifierProbe {
    public static void main(String[] args) throws Exception {
        if (args.length != 0) throw new IllegalArgumentException("arguments are not accepted");
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || password.isEmpty() || password.length() > 128) {
            throw new IllegalArgumentException("credential unavailable");
        }
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_p0_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_VERIFIER_PROBE");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet result = statement.executeQuery("SELECT CURRENT_USER")) {
                    if (!result.next() || !"etl_ai_p0_verifier".equals(result.getString(1))) {
                        throw new IllegalStateException("unexpected database identity");
                    }
                }
                try (ResultSet result = statement.executeQuery(
                        "SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1")) {
                    while (result.next()) { /* no data is emitted */ }
                }
            }
        }
        System.out.println("VERIFIER_SELECT_PASS");
    }
}
