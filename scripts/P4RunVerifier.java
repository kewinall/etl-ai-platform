import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Properties;

/** Independent read-only oracle for the API-created synthetic P4 Run. */
class P4RunVerifier {
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("stg_[0-9a-f]{32}")) {
            throw new IllegalArgumentException("fixed staging table required");
        }
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || password.isEmpty() || password.length() > 128) {
            throw new IllegalArgumentException("verifier credential unavailable");
        }
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_p0_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_RUN_VERIFY");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet rows = statement.executeQuery(
                        "SELECT c0001,c0002 FROM etl_ai_p4_trial." + args[0])) {
                    if (!rows.next() || !"001".equals(rows.getString(1)) ||
                            !"10.25".equals(rows.getString(2)) || rows.next()) {
                        throw new IllegalStateException("synthetic Run value oracle failed");
                    }
                }
            }
        }
        System.out.println("{\"staging_rows\":1,\"value_oracle\":\"PASS\"," +
                "\"final_write\":false}");
    }
}
