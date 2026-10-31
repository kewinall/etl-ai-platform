import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Properties;

/** Authenticate a dedicated trial identity without exposing any P0 data. */
class P4TrialRoleProbe {
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("etl_ai_trial_(runner|verifier|fencer)")) {
            throw new IllegalArgumentException("fixed trial role required");
        }
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || !password.matches("[A-Za-z0-9_-]{64}")) {
            throw new IllegalArgumentException("trial credential invalid");
        }
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", args[0]);
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_TRIAL_ROLE_PROBE");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                try (ResultSet rows = statement.executeQuery("SELECT CURRENT_USER")) {
                    if (!rows.next() || !args[0].equals(rows.getString(1)) || rows.next()) {
                        throw new IllegalStateException("trial identity mismatch");
                    }
                }
                try (ResultSet ignored = statement.executeQuery(
                        "SELECT 1 FROM etl_ai_p0_20261028.target_customer_counts LIMIT 1")) {
                    throw new IllegalStateException("trial identity can read P0 data");
                } catch (SQLException denied) {
                    if (!"42501".equals(denied.getSQLState())) {
                        throw new IllegalStateException("P0 denial not proven");
                    }
                }
            }
        }
        System.out.println("{\"status\":\"ROLE_ISOLATED\",\"read_only\":true}");
    }
}
